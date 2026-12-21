from ..permissions import IsApprovedBondmaker
from rest_framework.response import Response
from rest_framework import status
from rest_framework import generics
from django.utils import timezone
from datetime import timedelta
from django.shortcuts import get_object_or_404
from ..pagination import ActivityFeedPagination, BondmakerPagination, UserSwipeDeckPagination
from django.core.exceptions import ValidationError
from django.db.models import F
from ..location_utils import distance_km_expression
from ..models import UserMatch, UserInteraction, Visibility, MatchRequest, Report
from django.contrib.auth import get_user_model
from dating.tasks import notify_user
from ..serializers import SentLikeSerializer, MatchQueueSerializer, UserInteractionSerializer, MatchRequestSerializer, BondmakerMatchActionSerializer, BondmakerMatchActionResponseSerializer, UserSwipeCardSerializer, StaticUserProfileSerializer, MatchedUserSerializer, IncomingPendingMatchSerializer
from ..services.match_service import reject_match_request
from ..services import health_service
from ..services import subscription_service
from ..services import taste_engine
from ..services.wallet_service import InsufficientFunds
from ..services.match_service import (
    LIKE_COST,
    REQUEST_TTL,
    cancel_match_request,
    accept_match_request,
    bondmaker_for,
    create_match_request,
    is_visible_under,
)
from django.db import transaction
from rest_framework.permissions import IsAuthenticated
from drf_spectacular.utils import extend_schema, OpenApiParameter
from django.db.models import Prefetch, Q
from rest_framework.decorators import action

User = get_user_model()


@extend_schema(
    tags=["Matchmaker"],
    )
class MatchRequestCreateView(generics.GenericAPIView):
    serializer_class = MatchRequestSerializer
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        bondmaker = get_object_or_404(User, id=serializer.validated_data["bondmaker_id"])
        target_user = get_object_or_404(User, id=serializer.validated_data["target_user_id"])
        if not is_visible_under(target_user, bondmaker):
            return Response(
                {"detail": "This person is not visible under that bondmaker."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            match_request, user_match = create_match_request(
                requester=request.user,
                bondmaker=bondmaker,
                target_user=target_user,
                coins=LIKE_COST,
            )
        except ValidationError as e:
            return Response(
                {"detail": e.messages[0] if e.messages else str(e)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Update Notification Table
        # Send push notification to bondmaker
        notify_user.delay(
            user_id=match_request.bondmaker.id,
            title="New Match Request",
            message=f"{request.user.name} liked {user_match.user2.name}.",
            data={"type": "match_request", "match_request_id": str(match_request.id)},
        )

        return Response(
            {
                "match_request_id": match_request.id,
                "user_match_id": user_match.id,
                "status": user_match.status,
            },
            status=201,
        )


@extend_schema(
    tags=["Bondmaker"],
    )
class MatchQueueView(generics.ListAPIView):
    """Pending match requests awaiting this bondmaker's approve/reject decision."""

    permission_classes = [IsAuthenticated, IsApprovedBondmaker]
    serializer_class = MatchQueueSerializer
    pagination_class = ActivityFeedPagination

    def get_queryset(self):
        return (
            MatchRequest.objects.filter(
                bondmaker=self.request.user,
                status="pending",
                # Past the reply window but not swept yet: already refunded soon.
                created_at__gt=timezone.now() - REQUEST_TTL,
            )
            .select_related(
                "requester__verification_status",
                "user_match__user2__verification_status",
            )
            .order_by("-created_at")
        )


@extend_schema(
    tags=["Coin"],
    )
class SentLikesView(generics.ListAPIView):
    """The likes this seeker sent, newest first.

    ?status=pending|accepted|rejected|expired|cancelled|completed, or
    ?status=closed for every like that ended without a match.
    """

    permission_classes = [IsAuthenticated]
    serializer_class = SentLikeSerializer
    pagination_class = ActivityFeedPagination

    STATUSES = {"pending", "accepted", "rejected", "expired", "cancelled", "completed"}

    def get_queryset(self):
        qs = (
            MatchRequest.objects.filter(requester=self.request.user)
            .select_related(
                "bondmaker",
                "user_match__user2__verification_status",
                "user_match__chat",
            )
            .order_by("-created_at", "-id")
        )
        status_param = self.request.query_params.get("status")
        if status_param == "closed":
            qs = qs.filter(status__in=["rejected", "expired", "cancelled"])
        elif status_param in self.STATUSES:
            qs = qs.filter(status=status_param)
        return qs


@extend_schema(
    tags=["Bondmaker"],
    )
# Bondmaker Accept/Reject View for match Request
class BondmakerMatchActionView(generics.GenericAPIView):
    permission_classes = [IsAuthenticated, IsApprovedBondmaker]
    serializer_class = BondmakerMatchActionSerializer

    @extend_schema(
        request=BondmakerMatchActionSerializer,
        responses=BondmakerMatchActionResponseSerializer,
        description="Bondmaker accepts or rejects a pending match request.",
    )
    def post(self, request, match_request_id):

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        action = serializer.validated_data["action"]

        # For mark_successful, match must be accepted. For others, pending.
        if action == "mark_successful":
            allowed_status = "accepted"
        else:
            allowed_status = "pending"

        requests = MatchRequest.objects.select_related("user_match__user1", "user_match__user2")
        if action == "mark_successful":
            # A match one of the pair exited can't be revived as successful
            requests = requests.exclude(user_match__status="cancelled")
        match_request = get_object_or_404(
            requests,
            id=match_request_id,
            bondmaker=request.user,
            status=allowed_status,
        )

        if action == "accepted":
            if health_service.health_for(request.user).tier == "suspended":
                return Response(
                    {"detail": "Your account is suspended, so you can't accept matches.", "code": "account_suspended"},
                    status=status.HTTP_403_FORBIDDEN,
                )
            user_match = getattr(match_request, "user_match", None)
            reason = (serializer.validated_data.get("reason") or "").strip()
            low_score = health_service.needs_reason(user_match)
            if low_score and len(reason) < 10:
                return Response(
                    {
                        "detail": "This match scores low. Tell us why it's a good match (at least 10 characters).",
                        "code": "low_score_reason_required",
                        "match_score": round(user_match.match_score),
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

        try:
            if action == "accepted":
                coins_earned, chat_id = accept_match_request(match_request.id)
                if low_score:
                    health_service.flag_low_score_accept(match_request, reason)
                response_data = {
                    "message": "Match accepted successfully",
                    "coins_earned": coins_earned,
                    "chat_id": chat_id,
                }
            elif action == "rejected":
                reject_match_request(match_request.id)
                response_data = {"message": "Match rejected successfully"}
        except ValidationError as e:
            # e.g. already processed by a concurrent request, or wallet mismatch
            return Response(
                {"detail": e.messages[0] if e.messages else str(e)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if action in ("accepted", "rejected"):
            health_service.after_decision(request.user)

        if action == "mark_successful":
            with transaction.atomic():
                match_request.status = "completed"
                match_request.save(update_fields=["status"])
                if hasattr(match_request, "user_match"):
                    match_request.user_match.status = "matched"
                    match_request.user_match.save(update_fields=["status"])
            response_data = {"message": "Match marked as successful."}

        return Response(response_data, status=status.HTTP_200_OK)


class _SwipeRejected(Exception):
    """Abort the swipe transaction (so it doesn't count) and answer with `response`."""

    def __init__(self, response, outcome="failed"):
        super().__init__()
        self.response = response
        self.outcome = outcome  # why a love tap didn't go out (it still counts as love)


SWIPE_TYPES = {"like", "pass", "dislike", "super_like"}
# Swipe -> what the taste engine learns from it.
LOVE_SIGNAL_KIND = {"like": "love", "super_like": "love", "pass": "pass", "dislike": "pass"}


@extend_schema(
    tags=["Coin"],
    )
class UserInteractionView(generics.CreateAPIView):
    """
    Records a swipe or another interaction with a profile.

    LIKE: holds LIKE_COST coins and opens a match request with the bondmaker the
    person is visible under.
    PASS / DISLIKE: remembered, so the profile leaves the deck.
    BLOCK / REPORT: relationship marked blocked (report also filed).

    Likes and passes count toward the daily swipe limit (free plan); send the
    device timezone in X-Timezone so the limit resets at local midnight. Over
    the limit the answer is 429 with code "swipe_limit".

    Every love tap teaches the suggestion engine, even when the request
    can't go out (no coins, limit reached, person no longer visible).
    """

    serializer_class = UserInteractionSerializer
    permission_classes = [IsAuthenticated]

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        user = request.user
        target_user = serializer.validated_data["target_user"]
        interaction_type = serializer.validated_data["interaction_type"]
        metadata = serializer.validated_data.get("metadata", {})

        if target_user.id == user.id:
            return Response({"detail": "You can't interact with yourself."}, status=status.HTTP_400_BAD_REQUEST)

        notify = None
        try:
            with transaction.atomic():
                if interaction_type in SWIPE_TYPES:
                    try:
                        subscription_service.consume_swipe(user, request.headers.get("X-Timezone"))
                    except subscription_service.SwipeLimitReached as exc:
                        raise _SwipeRejected(Response(
                            {
                                "detail": "You've used today's free swipes.",
                                "code": "swipe_limit",
                                "resets_at": exc.resets_at.isoformat(),
                            },
                            status=status.HTTP_429_TOO_MANY_REQUESTS,
                        ), outcome="swipe_limit")

                if interaction_type == "like":
                    notify = self._like(user, target_user)
                elif interaction_type in ("block", "report"):
                    user_match, _ = UserMatch.objects.update_or_create(
                        user1=user,
                        user2=target_user,
                        defaults={"status": "blocked", "distance": user.get_distance_to(target_user) or 0},
                    )
                    if interaction_type == "report":
                        Report.objects.create(
                            reporter=user,
                            reported_user=target_user,
                            reason=metadata.get("reason", "other"),
                            description=metadata.get("description", ""),
                            user_match=user_match,
                        )

                UserInteraction.objects.update_or_create(
                    user=user,
                    target_user=target_user,
                    interaction_type=interaction_type,
                    defaults={"metadata": metadata},
                )
        except _SwipeRejected as rejected:
            self._learn(user, target_user, interaction_type, rejected.outcome)
            return rejected.response

        outcome = "sent" if interaction_type in ("like", "super_like") else "passed"
        self._learn(user, target_user, interaction_type, outcome)
        if notify:
            notify_user.delay(**notify)

        return Response(
            {
                "message": "Interaction recorded successfully",
                "interaction_type": interaction_type,
            },
            status=status.HTTP_201_CREATED,
        )

    @staticmethod
    def _learn(user, target_user, interaction_type, outcome):
        kind = LOVE_SIGNAL_KIND.get(interaction_type)
        if kind:
            taste_engine.record(user, target_user, kind, outcome)

    def _like(self, user, target_user) -> dict:
        bondmaker = bondmaker_for(target_user)
        if bondmaker is None:
            raise _SwipeRejected(Response(
                {"detail": "This person is not currently visible under a bondmaker.", "code": "not_visible"},
                status=status.HTTP_400_BAD_REQUEST,
            ), outcome="not_visible")

        try:
            match_request, user_match = create_match_request(
                requester=user,
                bondmaker=bondmaker,
                target_user=target_user,
                coins=LIKE_COST,
            )
        except InsufficientFunds:
            raise _SwipeRejected(Response(
                {"detail": "Not enough coins to send a like.", "code": "insufficient_coins"},
                status=status.HTTP_402_PAYMENT_REQUIRED,
            ), outcome="insufficient_coins")
        except ValidationError as exc:
            raise _SwipeRejected(Response(
                {"detail": exc.messages[0] if exc.messages else str(exc)},
                status=status.HTTP_400_BAD_REQUEST,
            ))

        return {
            "user_id": bondmaker.id,
            "title": "New Match Request",
            "message": f"{user.name} liked {target_user.name}. Review request.",
            "data": {
                "match_request_id": str(match_request.id),
                "user_match_id": str(user_match.id),
                "type": "match_request",
            },
        }


@extend_schema(
    tags=["Coin"],
    )
class UndoSwipeView(generics.GenericAPIView):
    """Take back the last swipe on a profile (Pro and Prime).

    A pass is forgotten so the profile comes back. A like that the bondmaker
    hasn't decided yet is cancelled and its coin refunded.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request):
        user = request.user
        if not subscription_service.entitlements_for(user).undo:
            return Response(
                {"detail": "Undo is part of Bondah Pro.", "code": "upgrade_required", "feature": "undo"},
                status=status.HTTP_403_FORBIDDEN,
            )

        target_id = request.data.get("target_user_id")
        if not str(target_id or "").isdigit():
            return Response({"detail": "target_user_id is required."}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            interaction = (
                UserInteraction.objects.select_for_update()
                .filter(user=user, target_user_id=int(target_id), interaction_type__in=SWIPE_TYPES)
                .order_by("-created_at")
                .first()
            )
            if interaction is None:
                return Response({"detail": "Nothing to undo."}, status=status.HTTP_404_NOT_FOUND)

            refunded = 0
            if interaction.interaction_type in ("like", "super_like"):
                try:
                    refunded = cancel_match_request(requester=user, target_user_id=int(target_id))
                except ValidationError as exc:
                    return Response(
                        {"detail": exc.messages[0] if exc.messages else str(exc), "code": "already_decided"},
                        status=status.HTTP_409_CONFLICT,
                    )
            undone = interaction.interaction_type
            interaction.delete()
            taste_engine.undo(user, int(target_id), undone)

        return Response({"undone": undone, "coins_refunded": refunded}, status=status.HTTP_200_OK)


@extend_schema(
    tags=["Explore"],
    parameters=[
        OpenApiParameter("min_age", int, OpenApiParameter.QUERY, required=False),
        OpenApiParameter("max_age", int, OpenApiParameter.QUERY, required=False),
        OpenApiParameter("gender", str, OpenApiParameter.QUERY, required=False),
        OpenApiParameter("max_distance", int, OpenApiParameter.QUERY, required=False),
        OpenApiParameter("religion", str, OpenApiParameter.QUERY, required=False),
        OpenApiParameter("genotype", str, OpenApiParameter.QUERY, required=False),
        OpenApiParameter("ethnicity", str, OpenApiParameter.QUERY, required=False),
        OpenApiParameter("have_kids", str, OpenApiParameter.QUERY, required=False),
        OpenApiParameter("want_kids", str, OpenApiParameter.QUERY, required=False),
        OpenApiParameter("education_level", str, OpenApiParameter.QUERY, required=False),
        OpenApiParameter("relationship_status", str, OpenApiParameter.QUERY, required=False),
        OpenApiParameter("online_only", bool, OpenApiParameter.QUERY, required=False),
    ],
    responses={200: StaticUserProfileSerializer(many=True)},
    description=(
        "Browse/explore users with comprehensive filters. "
        "Supports age range, gender, distance, lifestyle, and demographic filters."
    ),
)
class ExploreUsersView(generics.ListAPIView):
    serializer_class = StaticUserProfileSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        params = self.request.query_params

        qs = (
            User.objects.filter(is_active=True)
            .exclude(id=user.id)
            .exclude(is_matchmaker=True)
            # Both are shown on every row
            .select_related("role_selection")
            .prefetch_related("specialisations")
        )

        # Age filters using date_of_birth
        min_age = params.get("min_age")
        max_age = params.get("max_age")
        if min_age:
            from datetime import date
            max_dob = date.today().replace(year=date.today().year - int(min_age))
            qs = qs.filter(date_of_birth__lte=max_dob)
        if max_age:
            from datetime import date
            min_dob = date.today().replace(year=date.today().year - int(max_age))
            qs = qs.filter(date_of_birth__gte=min_dob)

        # Simple field filters
        simple_filters = {
            "gender": "gender",
            "religion": "religion",
            "genotype": "genotype",
            "ethnicity": "ethnicity",
            "have_kids": "have_kids",
            "want_kids": "want_kids",
            "education_level": "education_level",
        }
        for param, field in simple_filters.items():
            value = params.get(param)
            if value:
                qs = qs.filter(**{field: value})

        # Online only
        if params.get("online_only") in ("true", "1"):
            qs = qs.filter(last_seen__gte=timezone.now() - timedelta(minutes=3))

        # Distance filter
        max_distance = params.get("max_distance")
        if max_distance and user.has_location:
            qs = qs.annotate(
                distance_km=distance_km_expression(user.latitude, user.longitude)
            ).filter(distance_km__lte=float(max_distance))

        return qs.order_by("-last_seen")

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["request"] = self.request
        return context


@extend_schema(
    tags=["SwipeDeck"],
    )
class UserSwipeDeckView(generics.ListAPIView):
    """
    Returns users for swipe deck:
    - Only public users with active visibility
    - Exclude already swiped users
    - Filter by distance (optional max_distance query param, km)
    - Filter by age (optional min_age / max_age query params, inclusive).
      With an age filter, people without a date of birth are left out.
    """

    MIN_AGE = 18
    MAX_AGE = 120

    def _int_param(self, name, low, high):
        """A whole-number query param clamped to [low, high]; None when absent or not a number."""
        raw = self.request.query_params.get(name)
        if raw in (None, ""):
            return None
        try:
            value = int(float(raw))
        except (TypeError, ValueError):
            return None
        return max(low, min(high, value))

    @staticmethod
    def _years_before(day, years):
        """The same calendar day `years` earlier (29 Feb becomes 28 Feb)."""
        try:
            return day.replace(year=day.year - years)
        except ValueError:
            return day.replace(year=day.year - years, day=28)


    serializer_class = UserSwipeCardSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = UserSwipeDeckPagination

    ALL_COUNTRIES = object()  # Prime browsing everywhere

    def _country_scope(self):
        """ALL_COUNTRIES (Prime only), or the country to show (may be empty).

        Free and Pro always see their own country. Prime can pass
        ?scope=global for everywhere or ?country=<name> for one country.
        """
        user = self.request.user
        params = self.request.query_params
        if subscription_service.entitlements_for(user).global_access:
            if params.get("scope") == "global":
                return self.ALL_COUNTRIES
            if params.get("country"):
                return params["country"][:100]
        return user.country

    def list(self, request, *args, **kwargs):
        scope = self._country_scope()
        if scope is not self.ALL_COUNTRIES and not scope:
            # Limited to a country, but we don't know this user's yet.
            # Same shape as a normal page, so clients never special-case it.
            return Response(
                {
                    "count": 0,
                    "next": None,
                    "previous": None,
                    "results": [],
                    "reason": "location_required",
                },
                status=status.HTTP_200_OK,
            )
        return super().list(request, *args, **kwargs)

    def get_queryset(self):
        user = self.request.user
        max_distance = self._int_param("max_distance", 1, 20000)
        min_age = self._int_param("min_age", self.MIN_AGE, self.MAX_AGE)
        max_age = self._int_param("max_age", self.MIN_AGE, self.MAX_AGE)

        # 1. Only public visible users, in the country this user may browse
        visible_users = User.objects.filter(
            visibility_settings__visibility="public",
            visibility_settings__status="approved",
            visibility_settings__expires_at__gt=timezone.now(),
        )
        country = self._country_scope()
        if country is not self.ALL_COUNTRIES:
            visible_users = visible_users.filter(country=country)
        visible_users = visible_users.exclude(id=user.id).distinct()

        # 2. Exclude already swiped users
        swiped_ids = UserInteraction.objects.filter(user=user).values_list(
            "target_user_id", flat=True
        )
        visible_users = visible_users.exclude(id__in=swiped_ids)

        # 3. Age, on date of birth so it runs in the database (indexed).
        today = timezone.localdate()
        if min_age is not None:
            # Turned min_age on or before today.
            visible_users = visible_users.filter(
                date_of_birth__lte=self._years_before(today, min_age)
            )
        if max_age is not None:
            # Not yet max_age + 1.
            visible_users = visible_users.filter(
                date_of_birth__gt=self._years_before(today, max_age + 1)
            )

        # 4. Filter by max_distance if provided
        if max_distance and user.has_location:
            visible_users = visible_users.annotate(
                distance_km=distance_km_expression(user.latitude, user.longitude)
            )
            visible_users = visible_users.filter(
                distance_km__lte=max_distance)
            visible_users = visible_users.order_by("distance_km")
        else:
            visible_users = visible_users.order_by("-last_seen", "id")

        # One query for every card's bondmaker; the verified badge comes joined.
        return visible_users.select_related("verification_status").prefetch_related(
            Prefetch(
                "visibility_settings",
                queryset=Visibility.objects.filter(
                    visibility="public",
                    status="approved",
                    expires_at__gt=timezone.now(),
                ).select_related("bondmaker"),
                to_attr="active_public_visibilities",
            )
        )

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["request"] = self.request
        return context


@extend_schema(
    tags=["Bondmaker"],
    )
class UserMatchedListView(generics.ListAPIView):
    serializer_class = MatchedUserSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = BondmakerPagination

    def get_queryset(self):
        user = self.request.user

        return (
            UserMatch.objects.filter(Q(user1=user) | Q(user2=user),
                                     status="matched")
            .select_related("user1", "user2")
            .order_by("-updated_at")
        )


@extend_schema(
    tags=["Bondmaker"],
    )
class IncomingPendingMatchListView(generics.ListAPIView):
    serializer_class = IncomingPendingMatchSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = BondmakerPagination

    def get_queryset(self):
        return (
            UserMatch.objects
            .select_related("user1")
            .filter(
                user2=self.request.user,
                status="pending"
            )
            .order_by("-created_at")
        )
