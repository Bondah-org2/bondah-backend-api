from rest_framework.response import Response
from rest_framework import status
from rest_framework import generics
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from datetime import timedelta
from ..pagination import BondmakerPagination, BondmakerPublicPagination, PendingRequestListPagination, BondmakerSearchPagination
from django.db.models import F
from ..models import UserMatch, BondmakerSubscription, Specialisation, Visibility
from ..services.health_service import HIDDEN_TIERS
from ..services import bondmaker_activity, feed_service, health_service, visibility_services
from django.db.models import Prefetch

# Bond Story posts read per bondmaker for the search result photo strip.
RECENT_PHOTO_POSTS = 4
# Bondmaker genders a seeker can filter by.
GENDER_FILTERS = {"male", "female"}
from django.contrib.auth import get_user_model
from rest_framework import filters
from ..serializers import UserProfileDetailSerializer, PublicBondmakerProfileSerializer, BondmakerSubscriptionSerializer, SubscribeBondmakerSerializer, PendingMatchUserSerializer, BondmakerProfileUpdateSerializer, BondmakerSpecialisationSerializer, BondmakerSearchListSerializer, SpecialisationCategorySerializer, BondmakerDashboardSerializer, BondmakerAnalyticsSerializer, MatchedUserSerializer, SubscribeSerializer
from ..serializers.bondmakers import BondmakerBadgesSerializer, BondmakerProfilePageSerializer, LiveProfileSerializer, ReportBondmakerSerializer
from ..services import bondmaker_badges
from rest_framework import permissions
from ..permissions import IsApprovedBondmaker
from rest_framework.views import APIView
from rest_framework.permissions import AllowAny, IsAuthenticated
from drf_spectacular.utils import extend_schema, OpenApiParameter
from drf_spectacular.types import OpenApiTypes
from django.db.models import Q
from ..services.analytics_constants import ALLOWED_PERIODS, DEFAULT_PERIOD_DAYS
from ..services.analytics import BondmakerAnalyticsService
from ..services.dashboard import BondmakerDashboardService
from rest_framework.exceptions import PermissionDenied
from django.db.models import BooleanField, Count, Value

User = get_user_model()


def public_bondmakers():
    """Verified bondmakers anyone signed in may look at."""
    return (
        User.objects.filter(
            is_matchmaker=True,
            document_verifications__status="approved",
            document_verifications__is_authentic=True,
        )
        # Restricted and Suspended bondmakers are hidden from love seekers.
        .exclude(account_health__tier__in=HIDDEN_TIERS)
        .distinct()
        .prefetch_related("document_verifications", "specialisations")
    )


@extend_schema(tags=["Bondmaker"])
class BondmakerByUsernameView(generics.RetrieveAPIView):
    """The public profile behind a shared bondah.org/bondmaker/<username> link."""

    serializer_class = PublicBondmakerProfileSerializer
    permission_classes = [IsAuthenticated]

    def get_object(self):
        qs = public_bondmakers().annotate(verified=Value(True, output_field=BooleanField()))
        username = self.kwargs["username"]
        # Usernames are unique by exact spelling; links get retyped in any case
        found = qs.filter(username=username).first() or qs.filter(username__iexact=username).order_by("id").first()
        if found is None:
            raise Http404
        return found


@extend_schema(tags=["Bondmaker"])
class BondmakerProfilePageView(generics.RetrieveAPIView):
    """bondmaker/<id>/public/: the profile page love seekers see, with its counts."""

    serializer_class = BondmakerProfilePageSerializer
    permission_classes = [IsAuthenticated]

    def get_object(self):
        bondmaker = get_object_or_404(public_bondmakers(), pk=self.kwargs["pk"])
        bondmaker.verified = True  # public_bondmakers only holds verified ones
        bondmaker.live_profiles_count = visibility_services.live_profiles(bondmaker, self.request.user).count()
        bondmaker.followers_count = BondmakerSubscription.objects.filter(bondmaker=bondmaker, active=True).count()
        return bondmaker


@extend_schema(tags=["Bondmaker"])
class BondmakerLiveProfilesView(generics.ListAPIView):
    """bondmaker/<id>/live-profiles/: people publicly visible under this bondmaker."""

    serializer_class = LiveProfileSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = BondmakerPublicPagination

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Visibility.objects.none()
        bondmaker = get_object_or_404(public_bondmakers(), pk=self.kwargs["pk"])
        return visibility_services.live_profiles(bondmaker, self.request.user).select_related(
            "owner__verification_status"
        )


@extend_schema(tags=["Bondmaker"], request=ReportBondmakerSerializer)
class ReportBondmakerView(APIView):
    """POST bondmaker/<id>/report/ {reason, description}: goes to Team Bondah's reports."""

    permission_classes = [IsAuthenticated]
    throttle_scope = "report_write"
    reports_bondmakers = True

    def post(self, request, pk):
        # Also someone already hidden from love seekers
        person = get_object_or_404(User, pk=pk, is_matchmaker=self.reports_bondmakers)
        body = ReportBondmakerSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        try:
            _, created = health_service.report_person(
                reporter=request.user, person=person, **body.validated_data
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            {"reported": True, "already": not created},
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class ReportSeekerView(ReportBondmakerView):
    """POST users/<id>/report/ {reason, description}: the same, for a love seeker."""

    reports_bondmakers = False


@extend_schema(
    tags=["Bondmaker"],
    )
# bondmaker profile Detail view
class BondmakerProfileDetailView(generics.RetrieveAPIView):
    serializer_class = UserProfileDetailSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return (
            User.objects.filter(
                is_matchmaker=True,
                document_verifications__status="approved",
                document_verifications__is_authentic=True,
            )
            .distinct()
            .prefetch_related("document_verifications")
        )


# Bondmaker List view
@extend_schema(
    parameters=[
        OpenApiParameter(
            name="category",
            type=OpenApiTypes.STR,
            location=OpenApiParameter.QUERY,
            description="Filter by category. Can be repeated (?category=lgbtq&category=career) or comma-separated (?category=lgbtq,career)",
        ),
        OpenApiParameter(
            name="search",
            type=OpenApiTypes.STR,
            location=OpenApiParameter.QUERY,
            description="Search by name, username, location, city, state or specialisation",
        ),
        OpenApiParameter(
            name="with_photos",
            type=OpenApiTypes.BOOL,
            location=OpenApiParameter.QUERY,
            description="Include each bondmaker's latest Bond Story photos in recent_photos",
        ),
        OpenApiParameter(
            name="gender",
            type=OpenApiTypes.STR,
            location=OpenApiParameter.QUERY,
            description="Only bondmakers of this gender: male or female",
        ),
        OpenApiParameter(
            name="same_country",
            type=OpenApiTypes.BOOL,
            location=OpenApiParameter.QUERY,
            description="Only bondmakers in the seeker's country",
        ),
        OpenApiParameter(
            name="ordering",
            type=OpenApiTypes.STR,
            location=OpenApiParameter.QUERY,
            description="popular (most accepted matches) or newest; default is recommended",
        ),
    ]
)
@extend_schema(
    tags=["Bondmaker"],
    )
class PublicBondmakerListView(generics.ListAPIView):
    serializer_class = PublicBondmakerProfileSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = BondmakerPublicPagination

    def get_queryset(self):
        user = self.request.user

        qs = public_bondmakers().exclude(id=user.id)

        # Accepted matches (popularity). distinct=True because the
        # document_verifications join above can repeat a bondmaker's rows.
        # Every row here passed the approved + authentic document check, so
        # each one is verified.
        qs = qs.annotate(
            accepted_match_count=Count(
                "received_requests",
                filter=Q(received_requests__status="accepted"),
                distinct=True,
            ),
            verified=Value(True, output_field=BooleanField()),
        )

        # =========================
        # CATEGORY FILTER

        categories = self.request.query_params.getlist("category")

        if not categories:
            category_param = self.request.query_params.get("category")
            if category_param:
                categories = [c.strip() for c in category_param.split(",")]

        if categories:
            # User explicitly filtering
            qs = qs.filter(
                specialisations__category__in=categories
            ).distinct()

            # Optional: still rank by popularity
            return qs.order_by("-accepted_match_count", "-id")

        # RECOMMENDATION LOGIC
        user_categories = list(
            user.specialisations.values_list("category", flat=True)
        )

        if user_categories:
            qs = qs.annotate(
                match_score=Count(
                    "specialisations",
                    filter=Q(specialisations__category__in=user_categories),
                    distinct=True,
                )
            ).order_by("-match_score", "-accepted_match_count", "-id")
        else:
            # Cold start (no categories)
            qs = qs.order_by("-accepted_match_count", "-id")

        # =========================
        # SEARCH (applies to both cases)
        # =========================
        search = (self.request.query_params.get("search") or "").strip()[:100]
        if search:
            # Name, handle, place or interest. Interests match the category
            # key or its label ("lgbt", "Lavender Marriage").
            needle = search.lower()
            interests = [
                choice.value
                for choice in Specialisation.Category
                if needle in choice.value or needle in choice.label.lower()
            ]
            qs = qs.filter(
                Q(name__icontains=search) |
                Q(username__icontains=search) |
                Q(location__icontains=search) |
                Q(city__icontains=search) |
                Q(state__icontains=search) |
                Q(specialisations__category__in=interests)
            ).distinct()

        # =========================
        # FILTERS (search screen filter sheet)
        # =========================
        params = self.request.query_params
        gender = params.get("gender")
        if gender in GENDER_FILTERS:
            qs = qs.filter(gender=gender)

        if params.get("same_country") in ("1", "true"):
            # No country on the seeker's profile means nobody can match.
            qs = qs.filter(country__iexact=user.country) if user.country else qs.none()

        ordering = params.get("ordering")
        if ordering == "popular":
            qs = qs.order_by("-accepted_match_count", "-id")
        elif ordering == "newest":
            qs = qs.order_by("-date_joined", "-id")

        # Search results show each bondmaker's latest Bond Story photos.
        # One extra query per page: a per-author window over visible posts.
        if self.request.query_params.get("with_photos") in ("1", "true"):
            qs = qs.prefetch_related(
                Prefetch(
                    "posts",
                    queryset=feed_service.visible_posts(user)
                    .exclude(image_urls=[])
                    .only("id", "author_id", "image_urls", "created_at")
                    .order_by("-created_at")[:RECENT_PHOTO_POSTS],
                    to_attr="recent_photo_posts",
                )
            )

        return qs


@extend_schema(
    tags=["Bondmaker"],
    )
class BondmakerProfileUpdateView(generics.UpdateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = BondmakerProfileUpdateSerializer

    def get_object(self):
        return self.request.user

    def update(self, request, *args, **kwargs):
        """
        Update profile, create username if not set, and manage security questions
        """
        partial = kwargs.pop("partial", True)
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)

        # Return updated user profile including security questions
        response_serializer = self.get_serializer(instance)
        return Response(
            {
                "message": "Profile updated successfully",
                "status": "success",
                "data": response_serializer.data,
            },
            status=status.HTTP_200_OK,
        )


@extend_schema(
    tags=["Bondmaker"],
    )
# List View of User Subscribed to a Bondmaker
class SubscribedUsersForBondmakerView(generics.ListAPIView):
    serializer_class = BondmakerSubscriptionSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        bondmaker = self.request.user
        if not bondmaker.is_matchmaker:
            return User.objects.none()  # Only bondmakers can access

        # Get all users subscribed to this bondmaker
        subscriptions = BondmakerSubscription.objects.filter(
            bondmaker=bondmaker, active=True
        ).select_related("user")

        subscribed_user_ids = subscriptions.values_list("user_id", flat=True)

        # Return users who are subscribed to this bondmaker
        return User.objects.filter(id__in=subscribed_user_ids, looking_for_love=True)


@extend_schema(
    tags=["Bondmaker"],
    )
# Subcription view for Bondmaker
class SubscribeBondmakerView(generics.CreateAPIView):
    """Follow a bondmaker (free; lasts until you unfollow)."""

    serializer_class = SubscribeBondmakerSerializer
    permission_classes = [IsAuthenticated]

    def post(self, request, *args, **kwargs):
        bondmaker = User.objects.filter(id=request.data.get("bondmaker_id"), is_matchmaker=True).first()
        if bondmaker is None or bondmaker == request.user:
            return Response({"error": "Bondmaker not found"}, status=status.HTTP_404_NOT_FOUND)
        follow = _follow(request.user, bondmaker)
        return Response(
            {
                "message": "Following",
                "following": True,
                "subscription_id": follow.id,
                "start_date": follow.start_date,
                "active": True,
            }
        )


def _follow(user, bondmaker):
    follow, created = BondmakerSubscription.objects.get_or_create(
        bondmaker=bondmaker, user=user, defaults={"active": True}
    )
    started = created
    if not created and not follow.active:
        follow.active = True
        follow.start_date = timezone.now()
        follow.end_date = None
        follow.save(update_fields=["active", "start_date", "end_date"])
        started = True
    if started:
        bondmaker_activity.new_follower(follower_id=user.id, bondmaker_id=bondmaker.id)
    return follow


def _unfollow(follow):
    follow.active = False
    follow.end_date = timezone.now()
    follow.save(update_fields=["active", "end_date"])


@extend_schema(
    tags=["Subscription"],
    )
class SubscribeToggleView(generics.CreateAPIView):
    """bondmaker/follow/

    GET ?bondmaker=<id>: {"following", "followers_count"}.
    POST {"bondmaker": id}: follow or unfollow -> {"status": "followed" | "unfollowed", "following"}.
    """

    serializer_class = SubscribeSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, *args, **kwargs):
        bondmaker = User.objects.filter(id=request.query_params.get("bondmaker"), is_matchmaker=True).first()
        if bondmaker is None:
            return Response({"error": "Bondmaker not found"}, status=status.HTTP_404_NOT_FOUND)
        follows = BondmakerSubscription.objects.filter(bondmaker=bondmaker, active=True)
        return Response(
            {
                "following": follows.filter(user=request.user).exists(),
                "followers_count": follows.count(),
            }
        )

    def create(self, request, *args, **kwargs):
        bondmaker = User.objects.filter(id=request.data.get("bondmaker"), is_matchmaker=True).first()
        if bondmaker is None or bondmaker == request.user:
            return Response({"error": "Bondmaker not found"}, status=status.HTTP_404_NOT_FOUND)
        current = BondmakerSubscription.objects.filter(user=request.user, bondmaker=bondmaker, active=True).first()
        if current:
            _unfollow(current)
            return Response({"status": "unfollowed", "following": False})
        _follow(request.user, bondmaker)
        return Response({"status": "followed", "following": True})


@extend_schema(
    tags=["Bondmaker"],
    )
class EndBondmakerSubscriptionView(generics.UpdateAPIView):
    """Unfollow by follow id."""

    serializer_class = BondmakerSubscriptionSerializer
    permission_classes = [IsAuthenticated]

    def post(self, request, subscription_id, *args, **kwargs):
        follow = BondmakerSubscription.objects.filter(id=subscription_id, user=request.user, active=True).first()
        if follow is None:
            return Response({"error": "You're not following this bondmaker."}, status=404)
        _unfollow(follow)
        return Response({"message": "Unfollowed", "following": False})


@extend_schema(
    tags=["Subscription"],
    )
# All Subscribed User list view
class AllSubscribedUsersListView(generics.ListAPIView):
    serializer_class = BondmakerSubscriptionSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        bondmaker = self.request.user
        if not bondmaker.is_matchmaker:
            if not bondmaker.is_matchmaker:
                raise PermissionDenied("Only matchmakers can perform this operation")

        # Return all active subscriptions
        return (
            BondmakerSubscription.objects.filter(active=True, bondmaker=bondmaker)
            .select_related("user", "bondmaker")
            .distinct()
        )


@extend_schema(
    tags=["Bondmaker"],
    )
# list of pending MatchRequest for a Bondmaker
class BondmakerPendingMatchListView(generics.ListAPIView):
    serializer_class = PendingMatchUserSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = PendingRequestListPagination
    filter_backends = [filters.OrderingFilter, filters.SearchFilter]
    search_fields = ["user1__name", "user1__email"]
    ordering_fields = ["created_at"]
    ordering = ["-created_at"]

    def get_queryset(self):
        bondmaker = self.request.user

        if not bondmaker.is_matchmaker:
            return UserMatch.objects.none()

        return (
            UserMatch.objects.filter(
                match_request__bondmaker=bondmaker,
                status="pending",
            )
            .select_related("user1", "user2", "match_request")
            .order_by("-created_at")
        )


@extend_schema(
    tags=["Bondmaker"],
    )
class BondmakerSpecialisationView(generics.RetrieveUpdateAPIView):
    serializer_class = BondmakerSpecialisationSerializer
    permission_classes = [IsAuthenticated, IsApprovedBondmaker]

    def get_object(self):
        user = self.request.user

        return user


@extend_schema(
    tags=["Bondmaker"],
    )
class BondmakerSearchView(generics.ListAPIView):
    serializer_class = BondmakerSearchListSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = BondmakerSearchPagination

    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = [
        "username",
        "bio",
        "city",
        "state",
        # "country",
        "specialisations__category",
    ]
    ordering_fields = ["accepted_match_count"]
    ordering = ["-accepted_match_count"]

    def list(self, request, *args, **kwargs):
        if not request.user.country:
            return Response({
                "message": "Enable location access to see users in your region"
            }, status=status.HTTP_200_OK)

        response = super().list(request, *args, **kwargs)

        # If results are empty, check whether it's an out-of-region issue
        results = response.data.get("results", response.data)
        if not results:
            search_query = request.query_params.get("search", "")
            if search_query:
                out_of_region = User.objects.filter(
                    is_matchmaker=True,
                    username__icontains=search_query
                ).exclude(country=request.user.country).exists()

                if out_of_region:
                    return Response({
                        "message": f"This bondmaker is not available in your region ({request.user.country}).",
                        "results": []
                    }, status=status.HTTP_200_OK)

            return Response({
                "message": "No bondmakers found in your region matching your search.",
                "results": []
            }, status=status.HTTP_200_OK)

        return response

    def get_queryset(self):
        user = self.request.user

        queryset = (
            User.objects.filter(is_matchmaker=True, country=user.country)
            .exclude(account_health__tier__in=HIDDEN_TIERS)
            .prefetch_related("specialisations")
        )

        queryset = queryset.annotate(
            accepted_match_count=Count(
                "received_requests",
                filter=Q(received_requests__status__in=["accepted"]),
            )
        )

        # Location (query param OR fallback to user)
        city = self.request.query_params.get("city") or user.city
        state = self.request.query_params.get("state") or user.state
        # country = self.request.query_params.get("country") or user.country

        if city:
            queryset = queryset.filter(city__iexact=city)

        if state:
            queryset = queryset.filter(state__iexact=state)

        # if country:
        #     queryset = queryset.filter(country__iexact=country)

        # Category filter
        category = self.request.query_params.get("category")
        if category:
            categories = category.split(",")
            queryset = queryset.filter(
                specialisations__category__in=categories
            )

        return queryset.distinct()


@extend_schema(
    tags=["Bondmaker"],
    )
class SpecialisationCategoryListView(generics.GenericAPIView):
    serializer_class = SpecialisationCategorySerializer
    permission_classes = [AllowAny]

    def get(self, request):
        categories = [
            {
                "value": choice[0],
                "label": choice[1],
            }
            for choice in Specialisation.Category.choices
        ]
        return Response(categories)


@extend_schema(
    tags=["Bondmaker"],
    )
class BondmakerDashboardView(generics.GenericAPIView):
    serializer_class = BondmakerDashboardSerializer
    permission_classes = [IsAuthenticated, IsApprovedBondmaker]

    def get(self, request, *args, **kwargs):
        user = request.user

        service = BondmakerDashboardService(user)
        dashboard_data = service.get_dashboard_data()

        data = {
            "bondmaker_id": user.id,
            "bondmaker_name": user.name,
            "bondmaker_profile_picture": user.profile_picture,
            **dashboard_data,
        }

        serializer = self.get_serializer(data)
        return Response(serializer.data)


@extend_schema(tags=["Bondmaker"])
class BondmakerBadgesView(generics.GenericAPIView):
    """bondmaker/badges/: the signed-in bondmaker's badge showroom."""

    serializer_class = BondmakerBadgesSerializer
    permission_classes = [IsAuthenticated, IsApprovedBondmaker]

    def get(self, request, *args, **kwargs):
        return Response(self.get_serializer(bondmaker_badges.showroom(request.user)).data)


@extend_schema(
    tags=["Bondmaker"],
    )
class BondmakerAnalyticsView(generics.GenericAPIView):
    serializer_class = BondmakerAnalyticsSerializer
    permission_classes = [IsAuthenticated, IsApprovedBondmaker]

    # Declare the query param for Swagger
    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="days",
                description="Number of days for analytics. Allowed values: 30, 60, 120, 180",
                required=False,
                type=int,
                default=30,
            )
        ],
        responses=BondmakerAnalyticsSerializer,
        description="Retrieve bondmaker analytics for a given period",
    )
    def get(self, request):
        user = request.user

        # Get 'days' from query params, validate it
        try:
            days = int(request.query_params.get("days", DEFAULT_PERIOD_DAYS))
        except ValueError:
            days = DEFAULT_PERIOD_DAYS

        if days not in ALLOWED_PERIODS:
            return Response(
                {"detail": f"Invalid period. Allowed values: {list(ALLOWED_PERIODS)}"},
                status=400,
            )

        service = BondmakerAnalyticsService(user=user, days=days)
        data = service.get_analytics()

        serializer = self.get_serializer(data)
        return Response(serializer.data)


@extend_schema(
    tags=["Bondmaker"],
    )
class BondmakerAcceptedMatchesView(generics.ListAPIView):
    serializer_class = MatchedUserSerializer
    permission_classes = [IsAuthenticated, IsApprovedBondmaker]
    pagination_class = BondmakerPagination

    def get_queryset(self):
        bondmaker = self.request.user

        if not bondmaker.is_matchmaker:
            return UserMatch.objects.none()

        return (
            UserMatch.objects.filter(
                match_request__bondmaker=bondmaker,
                match_request__status="accepted",
                status="matched",
            )
            .select_related(
                "user1",
                "user2",
                "match_request",
            )
            .order_by("-updated_at")
        )


# ======================================== BONDMAKERS LEADERBOARD
@extend_schema(tags=["Bondmaker Leaderboard"])
class BondmakersLeaderboardView(APIView):
    """GET ?period=month (default) | week | all.

    Top bondmakers in my country by the weighted score, plus my own rank.
    Bondmakers only. See services/leaderboard_service.py for the rules.
    """

    permission_classes = [IsAuthenticated, IsApprovedBondmaker]

    def get(self, request):
        from ..services import leaderboard_service
        period = request.query_params.get("period", "month")
        if period not in leaderboard_service.PERIODS:
            period = "month"
        return Response(leaderboard_service.for_user(request.user, period))
