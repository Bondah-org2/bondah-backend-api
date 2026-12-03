from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from ..permissions import IsApprovedBondmaker
from ..services import daily_tasks, suggestion_service


class DailyTaskSerializer(serializers.Serializer):
    key = serializers.ChoiceField(choices=list(daily_tasks.TARGETS))
    target = serializers.IntegerField()
    progress = serializers.IntegerField()
    completed = serializers.BooleanField()


class DailyTasksSerializer(serializers.Serializer):
    date = serializers.DateField(help_text="Today, in UTC")
    streak = serializers.IntegerField(help_text="Days in a row with at least one completed task")
    active_days = serializers.ListField(
        child=serializers.IntegerField(), help_text="Days of this month with at least one completed task"
    )
    tasks = DailyTaskSerializer(many=True)


class ProfileReviewedSerializer(serializers.Serializer):
    user_id = serializers.IntegerField(min_value=1)


class _DailyTasksBase(APIView):
    permission_classes = [IsAuthenticated, IsApprovedBondmaker]

    def overview(self):
        return Response(DailyTasksSerializer(daily_tasks.overview(self.request.user)).data)


@extend_schema(tags=["Bondmaker"], responses=DailyTasksSerializer)
class DailyTasksView(_DailyTasksBase):
    """Today's tasks with progress, the streak and this month's active days."""

    def get(self, request):
        return self.overview()


@extend_schema(tags=["Bondmaker"], request=ProfileReviewedSerializer, responses=DailyTasksSerializer)
class ProfileReviewedView(_DailyTasksBase):
    """I opened this seeker's profile from Explore. 404 when they aren't in my Explore."""

    throttle_scope = "suggest_write"

    def post(self, request):
        body = ProfileReviewedSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        seeker = get_object_or_404(
            suggestion_service.explore_queryset(request.user, {}), pk=body.validated_data["user_id"]
        )
        daily_tasks.review_profile(request.user, seeker)
        return self.overview()


@extend_schema(tags=["Bondmaker"], request=None, responses=DailyTasksSerializer)
class InviteSharedView(_DailyTasksBase):
    """I shared an invitation to Bondah from the phone's share sheet."""

    throttle_scope = "suggest_write"

    def post(self, request):
        daily_tasks.record(request.user, daily_tasks.INVITE)
        return self.overview()
