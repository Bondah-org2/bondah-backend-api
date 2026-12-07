"""Recommended profiles for a love seeker ("Explore more profile")."""

from django.db.models import Exists, OuterRef, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import generics, serializers
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from ..models import MatchRequest, SuggestedMatch, User, UserMatch, Visibility
from ..serializers.users import (
    BondmakerSeekerProfileSerializer,
    SeekerProfilePageSerializer,
    has_verified_badge,
)
from ..services import recommendation_service


class RecommendedProfileSerializer(serializers.Serializer):
    id = serializers.IntegerField(source="user.id")
    name = serializers.CharField(source="user.name")
    age = serializers.IntegerField(source="user.age", allow_null=True)
    gender = serializers.CharField(source="user.gender", allow_null=True)
    bio = serializers.CharField(source="user.bio", allow_blank=True)
    profile_picture = serializers.CharField(source="user.profile_picture", allow_null=True)
    verified = serializers.SerializerMethodField()
    score = serializers.IntegerField()
    shared_qualities = serializers.ListField(child=serializers.CharField())
    same_goal = serializers.BooleanField()
    shared_hobbies = serializers.IntegerField()
    # Learned from swipes: your_type, loved_by_similar, likes_your_type.
    reasons = serializers.ListField(child=serializers.CharField())

    def get_verified(self, obj) -> bool:
        return has_verified_badge(obj.user)


@extend_schema(
    tags=["SwipeDeck"],
    responses=inline_serializer(
        "RecommendedProfiles",
        {
            "requires_visibility": serializers.BooleanField(),
            "results": RecommendedProfileSerializer(many=True),
        },
    ),
)
class RecommendedProfilesView(APIView):
    """Up to 20 people who fit what I'm looking for and none of my dealbreakers.

    requires_visibility is true (and results empty) until I'm visible myself.
    Liking or passing goes through users/interact/ like any swipe.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user
        if user.is_matchmaker or not recommendation_service.is_visible(user):
            return Response({"requires_visibility": not user.is_matchmaker, "results": []})
        results = recommendation_service.recommend(user)
        return Response(
            {
                "requires_visibility": False,
                "results": RecommendedProfileSerializer(results, many=True).data,
            }
        )


@extend_schema(tags=["SwipeDeck"])
class SeekerPublicProfileView(generics.RetrieveAPIView):
    """One love seeker's public profile: someone publicly visible right now,
    or someone a bondmaker suggested to me. Anyone else is a 404."""

    permission_classes = [IsAuthenticated]
    serializer_class = SeekerProfilePageSerializer

    def get_serializer_class(self):
        if self.request.user.is_matchmaker:
            return BondmakerSeekerProfileSerializer
        return SeekerProfilePageSerializer

    def get_object(self):
        viewer = self.request.user
        public_now = Visibility.objects.filter(
            owner=OuterRef("pk"), visibility="public", status="approved",
            expires_at__gt=timezone.now(),
        )
        suggested_to_me = SuggestedMatch.objects.filter(user=viewer, suggested_user=OuterRef("pk"))
        matched = UserMatch.objects.filter(
            Q(user1=viewer, user2=OuterRef("pk")) | Q(user1=OuterRef("pk"), user2=viewer), status="matched"
        )
        requested = UserMatch.objects.filter(
            user1=viewer, user2=OuterRef("pk"), match_request__status="pending"
        )
        allowed = Q(Exists(public_now)) | Q(Exists(suggested_to_me))
        if viewer.is_matchmaker:
            # A bondmaker vets the people on their Explore grid (visible in their
            # country), their clients and requesters, and anyone in their queue.
            visible_now = Visibility.objects.filter(
                owner=OuterRef("pk"), status="approved", expires_at__gt=timezone.now()
            )
            allowed |= (
                Q(Exists(visible_now), country=viewer.country)
                | Q(Exists(Visibility.objects.filter(owner=OuterRef("pk"), bondmaker=viewer)))
                | Q(Exists(MatchRequest.objects.filter(requester=OuterRef("pk"), bondmaker=viewer)))
            )
        qs = (
            User.objects.filter(pk=self.kwargs["pk"], is_active=True, is_matchmaker=False)
            .exclude(pk=viewer.pk)
            .filter(allowed)
            .annotate(
                is_public=Exists(public_now),
                is_matched=Exists(matched),
                is_requested=Exists(requested),
                suggestion_id=suggested_to_me.filter(status="pending").order_by("-id").values("id")[:1],
            )
            .select_related("verification_status")
        )
        return get_object_or_404(qs)
