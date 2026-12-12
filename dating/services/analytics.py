# analytics/services.py

from datetime import datetime, time, timedelta
from decimal import Decimal

from django.core.cache import cache
from django.db.models import Count, F, Q, Sum
from django.db.models.functions import Coalesce, TruncDate
from django.utils import timezone

from . import wallet_service
from .analytics_constants import ALLOWED_PERIODS, CHART_POINTS, DEFAULT_PERIOD_DAYS
from .bondmaker_levels import COUNTED_STATUSES, level_for
from ..models import (
    MatchRequest,
    Visibility,
    BondmakerSubscription,
    PostInteraction,
    PostComment,
    BondmakerTaskCompletion,
    DocumentVerification,
    PlatformSettings,
    Post,
    Report,
    RevenueRecord,
    UserSubscription,
    User,
    WalletTransaction,
)


# Constants
CACHE_TIMEOUT_SECONDS = 600  # 10 min cache
VISIBILITY_APPROVED = "approved"
INTERACTION_LIKE = "like"
TRENDING_STORIES = 3
TOP_COUNTRIES = 4


class BondmakerAnalyticsService:
    """The bondmaker Analytics screen: totals for the chosen period, the change
    against the period before it, and a CHART_POINTS-point series per metric."""

    def __init__(self, user, days=DEFAULT_PERIOD_DAYS):
        self.user = user
        self.days = days
        self.now = timezone.now()
        self.start_date = self.now - timedelta(days=days)
        self.previous_start = self.start_date - timedelta(days=days)

    # ==========================
    # PUBLIC ENTRY POINT
    # ==========================
    def get_analytics(self):
        """Return analytics from cache or compute fresh data."""
        cache_key = self._generate_cache_key()
        cached = cache.get(cache_key)
        if cached:
            return cached

        data = {
            "period_days": self.days,
            **self._get_match_metrics(),
            **self._get_live_profile_metrics(),
            **self._get_follower_metrics(),
            **self._get_engagement_metrics(),
            **self._get_earning_metrics(),
            **self._get_task_metrics(),
            "chart_data": self._get_chart_data(),
            "trending_stories": self._get_trending_stories(),
            "follower_breakdown": self._get_follower_breakdown(),
        }

        cache.set(cache_key, data, CACHE_TIMEOUT_SECONDS)
        return data

    # ==========================
    # TRENDING STORIES (the bondmaker's posts with the most reactions in the period)
    # ==========================
    def _get_trending_stories(self):
        posts = Post.objects.filter(author=self.user, is_active=True).annotate(
            period_likes=Count(
                "interactions",
                filter=Q(
                    interactions__interaction_type=INTERACTION_LIKE,
                    interactions__created_at__gte=self.start_date,
                ),
                distinct=True,
            ),
            period_comments=Count(
                "comments",
                filter=Q(comments__is_active=True, comments__created_at__gte=self.start_date),
                distinct=True,
            ),
        ).annotate(period_reactions=F("period_likes") + F("period_comments"))

        def top(order):
            rows = (
                posts.filter(**{f"{order}__gt": 0})
                .order_by(f"-{order}", "-created_at")
                .only("id", "content", "image_urls", "video_thumbnail", "created_at")[:TRENDING_STORIES]
            )
            return [
                {
                    "id": post.id,
                    "content": (post.content or "")[:140],
                    # A media reference; the response renderer signs it.
                    "thumbnail": next(iter((post.image_urls or []) + (post.video_thumbnail or [])), None),
                    "likes": post.period_likes,
                    "comments": post.period_comments,
                    "created_at": post.created_at,
                }
                for post in rows
            ]

        return {"viral": top("period_reactions"), "likes": top("period_likes"), "comments": top("period_comments")}

    # ==========================
    # FOLLOWER BREAKDOWN (who follows the bondmaker now)
    # ==========================
    def _get_follower_breakdown(self):
        followers = User.objects.filter(
            subscribes__bondmaker=self.user, subscribes__active=True
        )

        def by(field, limit=None):
            rows = followers.values(field).annotate(count=Count("id", distinct=True)).order_by("-count")
            counted = [{"key": row[field] or "unknown", "count": row["count"]} for row in rows]
            if limit and len(counted) > limit:
                rest = sum(row["count"] for row in counted[limit:])
                counted = counted[:limit] + [{"key": "other", "count": rest}]
            return counted

        today = timezone.localdate(self.now)

        def born_before(years):
            # Born on or before this date means at least `years` old today.
            try:
                return today.replace(year=today.year - years)
            except ValueError:  # 29 February
                return today.replace(year=today.year - years, day=28)

        ages = followers.aggregate(
            **{
                "18-24": Count("id", filter=Q(date_of_birth__gt=born_before(25)), distinct=True),
                "25-34": Count(
                    "id", filter=Q(date_of_birth__lte=born_before(25), date_of_birth__gt=born_before(35)), distinct=True
                ),
                "35-44": Count(
                    "id", filter=Q(date_of_birth__lte=born_before(35), date_of_birth__gt=born_before(45)), distinct=True
                ),
                "45+": Count("id", filter=Q(date_of_birth__lte=born_before(45)), distinct=True),
                "unknown": Count("id", filter=Q(date_of_birth__isnull=True), distinct=True),
            }
        )
        return {
            "gender": by("gender"),
            "age": [{"key": key, "count": count} for key, count in ages.items() if count],
            "relationship_status": by("relationship_status"),
            "location": by("country", limit=TOP_COUNTRIES),
        }

    # ==========================
    # QUERYSETS (shared by the totals and the chart)
    # ==========================
    def _accepted_matches(self):
        # Counted when accepted; older rows without decided_at fall back to created_at.
        # Completed ("Mark as successful") matches were accepted first, so they count too.
        return MatchRequest.objects.filter(
            bondmaker=self.user, status__in=COUNTED_STATUSES
        ).annotate(at=Coalesce("decided_at", "created_at"))

    def _likes(self):
        return PostInteraction.objects.filter(post__author=self.user, interaction_type=INTERACTION_LIKE)

    def _comments(self):
        return PostComment.objects.filter(post__author=self.user, is_active=True)

    def _follows(self):
        return BondmakerSubscription.objects.filter(bondmaker=self.user)

    def _earnings(self):
        return WalletTransaction.objects.filter(
            user=self.user,
            tx_type="credit",
            status="completed",
            payment_method__in=wallet_service.EARNING_KINDS,
        )

    def _tasks(self):
        return BondmakerTaskCompletion.objects.filter(bondmaker=self.user)

    def _current_and_previous(self, qs, field):
        stats = qs.aggregate(
            current=Count("pk", filter=Q(**{f"{field}__gte": self.start_date})),
            previous=Count(
                "pk",
                filter=Q(**{f"{field}__gte": self.previous_start, f"{field}__lt": self.start_date}),
            ),
        )
        return stats["current"] or 0, stats["previous"] or 0

    # ==========================
    # MATCHES AND LEVELS
    # ==========================
    def _get_match_metrics(self):
        stats = self._accepted_matches().aggregate(
            total=Count("pk"),
            current=Count("pk", filter=Q(at__gte=self.start_date)),
            previous=Count("pk", filter=Q(at__gte=self.previous_start, at__lt=self.start_date)),
        )
        total = stats["total"] or 0
        current = stats["current"] or 0
        previous = stats["previous"] or 0
        return {
            "matches": current,
            "matches_growth_percentage": self._calculate_growth(current, previous),
            "levels_unlocked": level_for(total) - level_for(total - current),
        }

    # ==========================
    # LIVE PROFILES (approved and not yet expired, public or private)
    # ==========================
    def _get_live_profile_metrics(self):
        stats = Visibility.objects.filter(bondmaker=self.user, status=VISIBILITY_APPROVED).aggregate(
            current=Count("id", filter=Q(expires_at__gt=self.now)),
            previous=Count("id", filter=Q(created_at__lte=self.start_date, expires_at__gt=self.start_date)),
        )
        current = stats["current"] or 0
        previous = stats["previous"] or 0
        return {
            "live_profiles": current,
            "live_profiles_growth_percentage": self._calculate_growth(current, previous),
        }

    # ==========================
    # FOLLOWERS
    # ==========================
    def _get_follower_metrics(self):
        # Follows are free and last until unfollowed (end_date = when).
        stats = self._follows().aggregate(
            current=Count("id", filter=Q(active=True)),
            at_start=Count(
                "id",
                filter=Q(start_date__lte=self.start_date)
                & (Q(end_date__isnull=True) | Q(end_date__gt=self.start_date)),
            ),
            new=Count("id", filter=Q(start_date__gte=self.start_date)),
            new_previous=Count(
                "id", filter=Q(start_date__gte=self.previous_start, start_date__lt=self.start_date)
            ),
        )
        current = stats["current"] or 0
        new = stats["new"] or 0
        return {
            "net_followers": current,
            "net_followers_growth_percentage": self._calculate_growth(current, stats["at_start"] or 0),
            "new_followers": new,
            "new_followers_growth_percentage": self._calculate_growth(new, stats["new_previous"] or 0),
        }

    # ==========================
    # ENGAGEMENT
    # ==========================
    def _get_engagement_metrics(self):
        likes, likes_previous = self._current_and_previous(self._likes(), "created_at")
        comments, comments_previous = self._current_and_previous(self._comments(), "created_at")
        return {
            "likes": likes,
            "likes_growth_percentage": self._calculate_growth(likes, likes_previous),
            "comments": comments,
            "comments_growth_percentage": self._calculate_growth(comments, comments_previous),
        }

    # ==========================
    # EARNINGS (coins credited as income, in dollars at the cash-out rate)
    # ==========================
    def _get_earning_metrics(self):
        stats = self._earnings().aggregate(
            current=Sum("amount", filter=Q(created_at__gte=self.start_date)),
            previous=Sum(
                "amount", filter=Q(created_at__gte=self.previous_start, created_at__lt=self.start_date)
            ),
        )
        current = stats["current"] or 0
        previous = stats["previous"] or 0
        return {
            "earnings": float(self._to_usd(current)),
            "earnings_coins": current,
            "earnings_growth_percentage": self._calculate_growth(current, previous),
        }

    # ==========================
    # TASKS
    # ==========================
    def _get_task_metrics(self):
        current, previous = self._current_and_previous(self._tasks(), "completed_at")
        return {
            "completed_tasks": current,
            "completed_tasks_growth_percentage": self._calculate_growth(current, previous),
        }

    # ==========================
    # CHART DATA
    # ==========================
    def _get_chart_data(self):
        """CHART_POINTS points covering the period, oldest first. Each point
        holds every charted metric for its slice of days, so the app can chart
        whichever metric card is selected without asking again."""
        step = max(1, self.days // CHART_POINTS)
        today = timezone.localdate(self.now)
        first_day = today - timedelta(days=step * CHART_POINTS - 1)
        since = timezone.make_aware(datetime.combine(first_day, time.min))

        series = {
            "matches": self._daily(self._accepted_matches(), "at", since),
            "likes": self._daily(self._likes(), "created_at", since),
            "comments": self._daily(self._comments(), "created_at", since),
            "new_followers": self._daily(self._follows(), "start_date", since),
            "completed_tasks": self._daily(self._tasks(), "completed_at", since),
            "earnings": self._daily(self._earnings(), "created_at", since, total=Sum("amount")),
        }

        points = [
            {"date": (first_day + timedelta(days=i * step)).isoformat(), **{name: 0 for name in series}}
            for i in range(CHART_POINTS)
        ]
        for name, by_day in series.items():
            for day, value in by_day.items():
                index = (day - first_day).days // step
                if 0 <= index < CHART_POINTS:
                    points[index][name] += value or 0
        for point in points:
            point["earnings"] = float(self._to_usd(point["earnings"]))
        return points

    @staticmethod
    def _daily(qs, field, since, total=None):
        """{day: count (or total)} for rows whose field falls on or after since."""
        rows = (
            qs.filter(**{f"{field}__gte": since})
            .annotate(day=TruncDate(field))
            .values("day")
            .annotate(value=total or Count("pk"))
            .order_by()
        )
        return {row["day"]: row["value"] for row in rows}

    # ==========================
    # UTILITIES
    # ==========================
    def _to_usd(self, coins) -> Decimal:
        if not coins:
            return Decimal("0")
        if not hasattr(self, "_rate"):
            # No rate until Team Bondah opens withdrawals: earnings show as $0.
            self._rate = PlatformSettings.current().coin_cash_rate_usd or Decimal("0")
        return (Decimal(coins) * self._rate).quantize(Decimal("0.01"))

    def _calculate_growth(self, current, previous):
        if previous == 0:
            return 100 if current > 0 else 0
        return round(((current - previous) / previous) * 100, 2)

    def _generate_cache_key(self):
        return _analytics_cache_key(self.user.id, self.days)

    def clear_cache(self):
        clear_bondmaker_analytics_cache(self.user.id)


def _analytics_cache_key(user_id, days):
    return f"bondmaker_analytics_{user_id}_{days}"


def clear_bondmaker_analytics_cache(user_id):
    """Drop every period's cached analytics for this bondmaker."""
    cache.delete_many([_analytics_cache_key(user_id, days) for days in ALLOWED_PERIODS])


# ---------------------------------------------------------------------------
# Overview statistics service used by admin/overview page
# ---------------------------------------------------------------------------


class OverviewAnalyticsService:
    """
    Enterprise-grade platform overview analytics service.
    Designed for Admin Overview Page.
    Cached, growth-aware, fine-grained.
    """

    def __init__(self, days=7):
        self.days = days
        self.now = timezone.now()
        self.start_date = self.now - timedelta(days=days)
        self.previous_start = self.start_date - timedelta(days=days)

    # ==========================================================
    # PUBLIC ENTRY
    # ==========================================================

    def get_overview(self):
        cache_key = self._generate_cache_key()
        cached = cache.get(cache_key)
        if cached:
            return cached

        data = {
            "period_days": self.days,
            "users_stats": self._get_user_stats(),
            "financial_summary": self._financial_summary(),
            "subscription_summary": self._subscription_summary(),
            "applications_stats": self._application_stats(),
            "reports_stats": self._report_stats(),
        }

        cache.set(cache_key, data, CACHE_TIMEOUT_SECONDS)
        return data

    # ==========================================================
    # USERS STATS
    # ==========================================================

    def _get_user_stats(self):
        total_seekers = User.objects.filter(is_matchmaker=False).count()

        total_bondmakers = User.objects.filter(
            is_matchmaker=True
        ).count()

        # New signups
        new_current = User.objects.filter(
            date_joined__gte=self.start_date
        ).count()

        new_previous = User.objects.filter(
            date_joined__range=(self.previous_start, self.start_date)
        ).count()

        # Applications (DocumentVerification)
        total_applications = DocumentVerification.objects.count()

        applications_current = DocumentVerification.objects.filter(
            uploaded_at__gte=self.start_date
        ).count()

        applications_previous = DocumentVerification.objects.filter(
            uploaded_at__range=(self.previous_start, self.start_date)
        ).count()

        return {
            "total_seekers": total_seekers,
            "total_bondmakers": total_bondmakers,
            "new_signups": new_current,
            "new_signups_growth_percentage": self._calculate_growth(
                new_current, new_previous
            ),
            "total_applications": total_applications,
            "applications_growth_percentage": self._calculate_growth(
                applications_current,
                applications_previous,
            ),
        }

    def _financial_summary(self):
        from ..models import Withdrawal

        # Withdrawals: what users asked to cash out and what Team Bondah paid.
        w = Withdrawal.objects.exclude(status="cancelled").aggregate(
            requests=Count("id", filter=Q(status__in=["pending", "paid"])),
            requested_usd=Sum("amount_usd", filter=Q(status__in=["pending", "paid"])),
            pending=Count("id", filter=Q(status="pending")),
            pending_usd=Sum("amount_usd", filter=Q(status="pending")),
            paid_usd=Sum("amount_usd", filter=Q(status="paid")),
        )

        # Real money received from the stores, after their fee.
        store = RevenueRecord.objects.aggregate(
            gross=Sum("amount_usd"), net=Sum("net_revenue_usd")
        )

        return {
            "total_estimated_payout": w["requested_usd"] or 0,
            "total_requests": w["requests"],
            "total_requests_sub": w["requested_usd"] or 0,
            "pending_payout": w["pending"],
            "pending_payout_sub": w["pending_usd"] or 0,
            "completed_payout": w["paid_usd"] or 0,
            "platform_revenue": store["net"] or 0,
            "store_revenue_gross": store["gross"] or 0,
        }

    def _subscription_summary(self):
        active = UserSubscription.objects.filter(status="active", end_date__gt=self.now)
        stats = active.aggregate(
            pro=Count("id", filter=Q(plan__name="pro")),
            prime=Count("id", filter=Q(plan__name="prime")),
            billing_issues=Count("id", filter=Q(billing_issue_at__isnull=False)),
            renewing=Count("id", filter=Q(auto_renew=True)),
        )
        return {
            "active_pro": stats["pro"],
            "active_prime": stats["prime"],
            "billing_issues": stats["billing_issues"],
            "renewing": stats["renewing"],
        }

    def _application_stats(self):
        pending_bondmaker = DocumentVerification.objects.filter(
            status="pending"
        ).count()

        processing_bondmaker = DocumentVerification.objects.filter(
            status="processing"
        ).count()

        approved_this_month = DocumentVerification.objects.filter(
            status="approved",
            verified_at__month=self.now.month,
            verified_at__year=self.now.year,
        ).count()

        rejected_this_month = DocumentVerification.objects.filter(
            status="rejected",
            updated_at__month=self.now.month,
            updated_at__year=self.now.year,
        ).count()

        return {
            "pending_bondmaker": pending_bondmaker,
            "processing_bondmaker": processing_bondmaker,
            "approved_this_month": approved_this_month,
            "rejected_this_month": rejected_this_month,
        }

    def _report_stats(self):
        total_reports = Report.objects.count()

        pending_reports = Report.objects.filter(
            resolved=False
        ).count()

        resolved_reports = Report.objects.filter(
            resolved=True
        ).count()

        return {
            "total_reports": total_reports,
            "pending_reports": pending_reports,
            "resolved_reports": resolved_reports,
        }

    # ==========================================================
    # UTILITIES
    # ==========================================================

    def _calculate_growth(self, current, previous):
        if previous == 0:
            return 100 if current > 0 else 0
        return round(((current - previous) / previous) * 100, 2)

    def _generate_cache_key(self):
        return f"platform_overview_{self.days}"

    def clear_cache(self):
        cache.delete(self._generate_cache_key())
