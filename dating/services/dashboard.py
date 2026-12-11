# dashboard/services.py

from django.utils import timezone
from django.core.cache import cache

from .bondmaker_badges import top_badge_key
from .bondmaker_levels import COUNTED_STATUSES, progress_for
from ..models import (
    MatchRequest,
    Visibility,
    BondmakerSubscription,
    UserProfileView,
)

CACHE_TIMEOUT = 600  # seconds (10 minutes)


class BondmakerDashboardService:
    def __init__(self, user):
        self.user = user
        self.now = timezone.now()

    # ==========================
    # PUBLIC ENTRY POINT
    # ==========================
    def get_dashboard_data(self):
        cache_key = self._generate_cache_key()
        cached = cache.get(cache_key)
        if cached:
            return cached

        data = self._build_dashboard()
        cache.set(cache_key, data, CACHE_TIMEOUT)
        return data

    # ==========================
    # CACHE KEY GENERATION
    # ==========================
    def _generate_cache_key(self):
        return f"bondmaker_dashboard_{self.user.id}"

    def clear_cache(self):
        """Clear the cached dashboard for this bondmaker."""
        cache.delete(self._generate_cache_key())

    # ==========================
    # BUILD DASHBOARD
    # ==========================
    def _build_dashboard(self):
        return {
            **self._get_level_metrics(),
            **self._get_profile_metrics(),
            **self._get_engagement_metrics(),
        }

    # ==========================
    # LEVEL & MATCH METRICS
    # ==========================
    def _get_level_metrics(self):
        total_accepted_matches = MatchRequest.objects.filter(
            bondmaker=self.user, status__in=COUNTED_STATUSES
        ).count()

        progress = progress_for(total_accepted_matches)
        return {
            "level": progress.level,
            "total_matches": total_accepted_matches,
            "matches_to_next_level": progress.matches_to_next_level,
            "progress_to_next_level": progress.progress_percentage,
            "badge": top_badge_key(total_accepted_matches),
        }

    # ==========================
    # LIVE PROFILES & SUBSCRIBERS
    # ==========================
    def _get_profile_metrics(self):
        active_subscriptions = BondmakerSubscription.objects.filter(
            bondmaker=self.user, active=True
        )

        live_profiles = Visibility.objects.filter(
            bondmaker=self.user, status="approved", expires_at__gt=self.now
        ).count()

        return {
            "live_profiles": live_profiles,
            "net_followers": active_subscriptions.count(),
        }

    # ==========================
    # PROFILE VIEWS
    # ==========================
    def _get_engagement_metrics(self):
        client_ids = BondmakerSubscription.objects.filter(
            bondmaker=self.user, active=True
        ).values_list("user_id", flat=True)

        profile_views = UserProfileView.objects.filter(
            viewed_user_id__in=client_ids
        ).count()

        return {"profile_views": profile_views}
