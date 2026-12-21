from .media_views import (
    MediaUploadCompleteView,
    MediaUploadCreateView,
    MediaUploadDetailView,
)
from django.urls import path, include
from .views import withdrawals as withdrawal_views
from .views import iap as iap_views
from .views.bondmakers import (
    BondmakerByUsernameView,
    BondmakerLiveProfilesView,
    BondmakerProfilePageView,
    ReportBondmakerView,
    ReportSeekerView,
)
from .views import daily_tasks as daily_task_views
from .views import health as health_views
from .views import onboarding as onboarding_views
from .views import support as support_views
from .views import liveness as liveness_views
from rest_framework.routers import DefaultRouter
from rest_framework_nested.routers import NestedDefaultRouter
from .views import (
    ActivityFeedView,
    ActivityDeleteView,
    FollowingListView,
    MatchQueueView,
    SentLikesView,
    NewsletterSignupView,
    GetPuzzleView,
    SubmitPuzzleAnswerView,
    # EarnCoinsView,
    # SpendCoinsView,
    JoinWaitlistView,
    SendNewsletterWelcomeEmailView,
    SendWaitlistConfirmationEmailView,
    SendGenericEmailView,
    # JobListView,
    # JobDetailView,
    # JobApplicationView,
    # JobOptionsView,
    AdminLoginView,
    UpdateAdminMemberView,
    RemoveAdminMemberView,
    CreateAdminMemberView,
    AdminTeamView,
    # AdminJobListView,
    # AdminJobCreateView,
    # AdminJobUpdateView,
    # AdminJobApplicationsView,
    # AdminJobApplicationDetailView,
    # AdminUpdateApplicationStatusView,
    AdminWaitlistListView,
    AdminNewsletterListView,
    AdminLogoutView,
    TranslationView,
    # SupportedLanguagesView,
    TranslationHistoryView,
    TranslationStatsView,
    # Mobile App Authentication Views
    UserLoginView,
    UserLogoutView,
    TokenRefreshView,
    ChangeLoginInfoView,
    ChangePasswordView,
    ChangeEmailView,
    TwoStepVerifyOTPView,
    TwoStepResendOTPView,
    PasswordResetView,
    PasswordResetConfirmView,
    UserProfileViews,
    AccountDeactivationView,
    AccountDeletionView,
    PreferencesView,
    NotificationSettingsView,
    LanguageSettingsView,
    DeviceRegistrationView,
    # OAuth Views
    SocialLoginView,
    AppleSignInCallbackView,
    OAuthLinkAccountView,
    OAuthUnlinkAccountView,
    SocialAccountsListView,
    # Age Verification
    VerifyAgeView,
    # Location Management Views
    LocationUpdateView,
    AddressGeocodeView,
    LocationPrivacyUpdateView,
    LocationPermissionsView,
    LocationHistoryView,
    NearbyUsersView,
    MatchPreferencesView,
    UserLocationProfileView,
    LocationStatisticsView,
    # Email and Phone Verification Views
    RegisterRequestOTPView,
    ResendEmailOTPView,
    RegisterRequestOTPView,
    UserRoleSelectionView,
    # Advanced Search and Discovery Views
    # UserSearchView,
    UserProfileDetailView,
    UserInteractionView,
    # UserRecommendationsView,
    # CategoryFilterView,
    UserInterestsView,
    # Chat and Messaging Views (NEW)
    ChatListView,
    ChatDetailView,
    SendMessageView,
    CreateChatView,
    ChatSyncView,
    ChatMarkReadView,
    ChatTypingView,
    ChatClearView,
    ChatExitMatchView,
    ChatReportView,
    MessageDetailView,
    # MessageListView,
    # MessageDetailView,
    # CallInitiateView,
    # CallAnswerView,
    # CallEndView,
    # ChatReportView,
    # MatchmakerIntroView,
    # Social Feed and Story Views (NEW)
    # PostCommentListView,
    # PostReportView,
    # PostShareView,
    # StoryViewSet,
    # FeedSearchView,
    # FeedSuggestionsView,
    # Live Session Views (NEW)
    # LiveSessionListView,
    # LiveSessionDetailView,
    # LiveSessionJoinView,
    # LiveSessionLeaveView,
    # New Figma Features
    UserSocialHandleListView,
    UserSocialHandleDetailView,
    UserSecurityQuestionListView,
    UserSecurityQuestionDetailView,
    DocumentVerificationListView,
    DocumentVerificationDetailView,
    # DocumentUploadView,
    # CreateUsernameView,
    UsernameUpdateView,
    # Subscription Plans Views (NEW FROM FIGMA)
    SubscriptionPlanListView,
    UserSubscriptionListView,
    UserSubscriptionDetailView,
    UserCurrentSubscriptionView,
    SwipeQuotaView,
    UserFeatureAccessView,
    # Bondcoin Wallet Views (NEW FROM FIGMA)
    BondcoinPackageListView,
    MyWalletView,
    MyLedgerView,
    # Virtual Gifting Views (NEW FROM FIGMA)
    GiftCatalogView,
    GiftCategoryListView,
    VirtualGiftListView,
    VirtualGiftDetailView,
    ConvertGiftView,
    ReceivedGiftListView,
    RedeemableGiftsView,
    RedeemGiftsView,
    SendGiftView,
    # Live Streaming Enhancement Views (NEW FROM FIGMA)
    LiveGiftListView,
    LiveJoinRequestListView,
    LiveJoinRequestDetailView,
    LiveJoinRequestManageView,
    LiveSessionGiftersView,
    PaymentMethodListView,
    PaymentTransactionListView,
    PaymentTransactionDetailView,
    # Firebase Integration Views
    # FirebaseLoginView,
    # FirebaseUserProfileView,
    # FirebaseMatchView,
    # FirebaseMatchesListView,
    # FirebasePushNotificationView,
    AdminBondmakerReviewView,
    AdminPendingBondmakersView,
    UserRoleStatusView,
    AdminBondmakerListView,
    PublicBondmakerListView,
    BondmakerProfileDetailView,
    SubscribeBondmakerView,
    SubscribeToggleView,
    EndBondmakerSubscriptionView,
    AllSubscribedUsersListView,
    SubscribedUsersForBondmakerView,
    # BondmakerMatchCreateView,
    BondmakerSuggestionView,
    BondmakerExploreView,
    RecommendedProfilesView,
    SeekerPublicProfileView,
    BondmakerClientsView,
    LikeSuggestionView,
    PassSuggestionView,
    SetVisibilityView,
    EndVisibilityView,
    MyVisibilityListView,
    RenewVisibilityView,
    GlobalPublicUsersListView,
    PrivateUsersForBondmakerListView,
    MatchRequestCreateView,
    AdminClearWalletFlagView,
    AdminFlaggedWalletListView,
    AdminPlatformSettingsView,
    AdminGiftCategoryListView,
    AdminGiftDetailView,
    AdminGiftListCreateView,
    AdminStoreEventDetailView,
    AdminStoreEventListView,
    AdminStoreEventReprocessView,
    AdminSubscriptionListView,
    UndoSwipeView,
    BondmakerMatchActionView,
    PasswordResendOTPView,
    PasswordResetVerifyOTPView,
    PasswordResetConfirmView,
    UserSwipeDeckView,
    ExploreUsersView,
    BondmakerPendingMatchListView,
    BondmakerProfileUpdateView,
    VerifyOTPView,
    ConfirmRegistrationView,
    ApproveVisibilityView,
    PendingVisibilityListView,
    BondmakerSearchView,
    BondmakerSpecialisationView,
    SpecialisationCategoryListView,
    BondmakerDashboardView,
    BondmakerAnalyticsView,
    BondmakerBadgesView,
    VisibilityStatusView,
    UserMatchedListView,
    IncomingPendingMatchListView,
    SuggestedMatchView,
    BondCircleCreateView,
    BondCircleListView,
    AddBondCircleMembersView,
    BondCirclePostCreateView,
    BondCircleFeedView,
    TogglePostLikeView,
    BondmakerAcceptedMatchesView,
    CreateCommentView,
    PostViewSet,
    PostCommentViewSet,
    AdminOverviewView,
    ChatMessagesView,
    SelfieSubmissionView,
    UserSelfieListView,
    AdminPendingBondmakerDetailView,
    AdminBondmakerStatsView,

    BondmakersLeaderboardView,
)
from .views.liveness import (
    StartLivenessCheckView,
    SubmitLivenessImagesView,
    SubmitLivenessVideoView,
    LivenessCheckStatusView,
    RetryLivenessCheckView,
    UserVerificationStatusView
)

router = DefaultRouter()
router.register(r"bondstory/posts", PostViewSet, basename="bondstory-posts")
# router.register(r"stories", StoryViewSet, basename="stories")

# Nested router for comments under posts
posts_router = NestedDefaultRouter(router, r"bondstory/posts", lookup="post")  # lookup='post' ensures post_pk
posts_router.register(r"bondstory/comments", PostCommentViewSet, basename="post-comments")


urlpatterns = [
    # Public API endpoints
    # path("create-user/", UserCreateView.as_view(), name="create-user"),

    # ---------------------------------------
    #           Newsletter
    # ---------------------------------------

    #TODO: Check if both endpoints are needed or not and remove one: newsletter/signup/ and newsletter/subscribe/
    path(
        "newsletter/signup/", NewsletterSignupView.as_view(), name="newsletter-signup"
    ),
    path(
        "newsletter/subscribe/",
        NewsletterSignupView.as_view(),
        name="newsletter-subscribe",
    ),
    path(
        "email/send-newsletter-welcome/",
        SendNewsletterWelcomeEmailView.as_view(),
        name="send-newsletter-welcome",
    ),
    path(
        "email/send-waitlist-confirmation/",
        SendWaitlistConfirmationEmailView.as_view(),
        name="send-waitlist-confirmation",
    ),
    path("email/send/", SendGenericEmailView.as_view(), name="send-generic-email"),

    # ---------------------------------------
    #           Puzzles
    # ---------------------------------------
    path("puzzle/", GetPuzzleView.as_view(), name="get-puzzle"),
    path("puzzle/verify/", SubmitPuzzleAnswerView.as_view(), name="verify-puzzle"),

    # path("coins/earn/", EarnCoinsView.as_view(), name="earn-coins"),
    # path("coins/spend/", SpendCoinsView.as_view(), name="spend-coins"),

    # ---------------------------------------
    #           Join waitlist
    # ---------------------------------------
    
    path("waitlist/", JoinWaitlistView.as_view(), name="join-waitlist"),
    
    # path("jobs/", JobListView.as_view(), name="job-list"),
    # path("jobs/<int:id>/", JobDetailView.as_view(), name="job-detail"),
    # path("jobs/apply/", JobApplicationView.as_view(), name="job-application"),
    # path("jobs/options/", JobOptionsView.as_view(), name="job-options"),

    # ---------------------------------------
    #       Translation API endpoints
    # ---------------------------------------

    # path("translate/", TranslationView.as_view(), name="translate"),
    path(
        "translate/languages/",
        TranslationView.as_view(),
        name="supported-languages",
    ),
    path(
        "translate/history/",
        TranslationHistoryView.as_view(),
        name="translation-history",
    ),
    path("translate/stats/", TranslationStatsView.as_view(), name="translation-stats"),


    # ---------------------------------------
    #       Admin API endpoints
    # ---------------------------------------
    path("admin/login/", AdminLoginView.as_view(), name="admin-login"),
    path(
        "principal/token/refresh/",
        TokenRefreshView.as_view(),
        name="token-refresh"
    ),
    path("admin/logout/", AdminLogoutView.as_view(), name="admin-logout"),
    path(
        "admin/members/<int:pk>/update/",
        UpdateAdminMemberView.as_view(),
        name="update-team-member"
    ),
    path(
        "admin/team/<int:pk>/delete/",
        RemoveAdminMemberView.as_view(),
        name="delete-team-member"
    ),
    path(
        "admin/member/create/",
        CreateAdminMemberView.as_view(),
        name="create-team-member"
    ),
    path(
        "admin/team/",
        AdminTeamView.as_view(),
        name="team-list"
    ),

    # path("admin/jobs/", AdminJobListView.as_view(), name="admin-job-list"),
    # path("admin/jobs/create/", AdminJobCreateView.as_view(), name="admin-job-create"),
    # path(
    #     "admin/jobs/<int:job_id>/update/",
    #     AdminJobUpdateView.as_view(),
    #     name="admin-job-update",
    # ),
    # path(
    #     "admin/applications/",
    #     AdminJobApplicationsView.as_view(),
    #     name="admin-applications",
    # ),
    # path(
    #     "admin/applications/<int:application_id>/",
    #     AdminJobApplicationDetailView.as_view(),
    #     name="admin-application-detail",
    # ),
    # path(
    #     "admin/applications/<int:application_id>/status/",
    #     AdminUpdateApplicationStatusView.as_view(),
    #     name="admin-update-application-status",
    # ),
    path(
        "admin/waitlist/", AdminWaitlistListView.as_view(), name="admin-waitlist-list"
    ),
    path(
        "admin/newsletter/",
        AdminNewsletterListView.as_view(),
        name="admin-newsletter-list",
    ),

    # Admin OverView
    path("admin/overview/", AdminOverviewView.as_view(), name="admin-overview"),
    # Withdrawals (Team Bondah pays them by hand)
    path("admin/withdrawals/", withdrawal_views.AdminWithdrawalListView.as_view(), name="admin-withdrawals"),
    path("admin/withdrawals/<int:pk>/", withdrawal_views.AdminWithdrawalDetailView.as_view(), name="admin-withdrawal-detail"),
    path("admin/withdrawals/<int:pk>/approve/", withdrawal_views.AdminApproveWithdrawalView.as_view(), name="admin-withdrawal-approve"),
    path("admin/withdrawals/<int:pk>/reject/", withdrawal_views.AdminRejectWithdrawalView.as_view(), name="admin-withdrawal-reject"),
    # Reports and bondmaker account health (Team Bondah)
    # Onboarding, bondmaker applications and account status (phase 11)
    path("admin/me/", onboarding_views.AdminMeView.as_view(), name="admin-me"),
    path("admin/applications/", onboarding_views.AdminApplicationListView.as_view(), name="admin-applications"),
    path("admin/applications/stats/", onboarding_views.AdminApplicationStatsView.as_view(), name="admin-application-stats"),
    path("admin/applications/<int:pk>/", onboarding_views.AdminApplicationDetailView.as_view(), name="admin-application-detail"),
    path("admin/applications/<int:pk>/review/", onboarding_views.AdminApplicationReviewView.as_view(), name="admin-application-review"),
    path("admin/support/", support_views.AdminSupportListView.as_view(), name="admin-support"),
    path("admin/support/stats/", support_views.AdminSupportStatsView.as_view(), name="admin-support-stats"),
    path("admin/support/<int:pk>/messages/", support_views.AdminSupportMessagesView.as_view(), name="admin-support-messages"),
    path("admin/support/<int:pk>/reply/", support_views.AdminSupportReplyView.as_view(), name="admin-support-reply"),
    path("admin/support/<int:pk>/status/", support_views.AdminSupportStatusView.as_view(), name="admin-support-status"),
    path("admin/users/", onboarding_views.AdminUserListView.as_view(), name="admin-users"),
    path("admin/users/<int:user_id>/status/", onboarding_views.AdminUserStatusView.as_view(), name="admin-user-status"),
    path("admin/reports/", health_views.AdminReportListView.as_view(), name="admin-reports"),
    path("admin/reports/content/", health_views.AdminContentReportListView.as_view(), name="admin-content-reports"),
    path("admin/reports/content/<int:pk>/review/", health_views.AdminContentReportActionView.as_view(action="review"), name="admin-content-report-review"),
    path("admin/reports/content/<int:pk>/resolve/", health_views.AdminContentReportActionView.as_view(action="resolve"), name="admin-content-report-resolve"),
    path("admin/reports/content/<int:pk>/dismiss/", health_views.AdminContentReportActionView.as_view(action="dismiss"), name="admin-content-report-dismiss"),
    path("admin/reports/<int:pk>/review/", health_views.AdminReportActionView.as_view(action="review"), name="admin-report-review"),
    path("admin/reports/<int:pk>/resolve/", health_views.AdminReportActionView.as_view(action="resolve"), name="admin-report-resolve"),
    path("admin/reports/<int:pk>/dismiss/", health_views.AdminReportActionView.as_view(action="dismiss"), name="admin-report-dismiss"),
    path("admin/health/flags/", health_views.AdminFlagListView.as_view(), name="admin-health-flags"),
    path("admin/health/flags/<int:pk>/review/", health_views.AdminFlagReviewView.as_view(), name="admin-health-flag-review"),
    path("admin/health/bondmakers/", health_views.AdminHealthListView.as_view(), name="admin-health-list"),
    path("admin/health/bondmakers/<int:user_id>/", health_views.AdminHealthDetailView.as_view(), name="admin-health-detail"),
    path("admin/health/bondmakers/<int:user_id>/strikes/", health_views.AdminAddStrikeView.as_view(), name="admin-health-add-strike"),
    path("admin/health/bondmakers/<int:user_id>/suspension/", health_views.AdminSuspensionView.as_view(), name="admin-health-suspension"),
    path("admin/health/strikes/<int:pk>/revoke/", health_views.AdminRevokeStrikeView.as_view(), name="admin-health-revoke-strike"),
    # Coin and store finance (Bondah-Admin-System > Finance)
    path("admin/finance/wallets/flagged/", AdminFlaggedWalletListView.as_view(), name="admin-flagged-wallets"),
    path("admin/finance/wallets/<int:user_id>/clear-flag/", AdminClearWalletFlagView.as_view(), name="admin-clear-wallet-flag"),
    path("admin/finance/store-events/", AdminStoreEventListView.as_view(), name="admin-store-events"),
    path("admin/finance/store-events/<int:pk>/", AdminStoreEventDetailView.as_view(), name="admin-store-event-detail"),
    path("admin/finance/store-events/<int:pk>/reprocess/", AdminStoreEventReprocessView.as_view(), name="admin-store-event-reprocess"),
    path("admin/settings/platform/", AdminPlatformSettingsView.as_view(), name="admin-platform-settings"),
    path("admin/gifts/", AdminGiftListCreateView.as_view(), name="admin-gifts"),
    path("admin/gifts/categories/", AdminGiftCategoryListView.as_view(), name="admin-gift-categories"),
    path("admin/gifts/<int:pk>/", AdminGiftDetailView.as_view(), name="admin-gift-detail"),
    path("admin/finance/subscriptions/", AdminSubscriptionListView.as_view(), name="admin-subscriptions"),
    path("swipes/quota/", SwipeQuotaView.as_view(), name="swipe-quota"),
    path("users/interact/undo/", UndoSwipeView.as_view(), name="undo-swipe"),


    # ---------------------------------------
    #   Mobile App Authentication Endpoints
    # ---------------------------------------
    path(
        "auth/register/request-otp/",
        RegisterRequestOTPView.as_view(),
        name="request-email-otp",
    ),
    path(
        "auth/register/resend-otp/",
        ResendEmailOTPView.as_view(),
        name="resend-email-otp",
    ),
    path(
        "auth/register/confirm/",
        ConfirmRegistrationView.as_view(),
        name="confirm - signin",
    ),
    path(
        "auth/register/verify-otp/",
        VerifyOTPView.as_view(),
        name="verify-email-otp",
    ),

    path("auth/login/", UserLoginView.as_view(), name="user-login"),
    path("auth/logout/", UserLogoutView.as_view(), name="user-logout"),
    path("auth/refresh/", TokenRefreshView.as_view(), name="token-refresh"),
    path("auth/change-password/", ChangePasswordView.as_view(), name="change-password"),
    path("auth/change-email/", ChangeEmailView.as_view(), name="change-email"),
    path("auth/change-login-info/", ChangeLoginInfoView.as_view(), name="change-login-info"),
    path("auth/two-step-verification/verify/", TwoStepVerifyOTPView.as_view(), name="two-step-verify"),
    path("auth/two-step-verification/resend/", TwoStepResendOTPView.as_view(), name="two-step-resend"),
    path("auth/password-reset/", PasswordResetView.as_view(), name="password-reset"),
    path(
        "auth/password-reset-confirm/",
        PasswordResetConfirmView.as_view(),
        name="password-reset-confirm",
    ),
    path(
        "auth/password-reset-otp-verify/",
        PasswordResetVerifyOTPView.as_view(),
        name="password-reset-verify",
    ),
    path("auth/password/reset/resend-otp/", PasswordResendOTPView.as_view(), name="password-reset-resend"),


    path("auth/profile/", UserProfileViews.as_view(), name="user-profile"),
    path(
        "auth/deactivate/account", AccountDeactivationView.as_view(), name="account-deactivate"
    ),
    path("auth/deactivate/account/", AccountDeactivationView.as_view()),
    path("auth/account/delete/", AccountDeletionView.as_view(), name="account-delete"
    ),
    path(
        "auth/notifications/",
        NotificationSettingsView.as_view(),
        name="notification-settings",
    ),
    path("auth/language/", LanguageSettingsView.as_view(), name="language-settings"),
    path("auth/preferences/", PreferencesView.as_view(), name="preferences"),
    path(
        "auth/device-register/",
        DeviceRegistrationView.as_view(),
        name="device-register",
    ),
    # Google and Apple sign-in through Firebase Auth (views/oauth.py)
    path("oauth/social-login/", SocialLoginView.as_view(), name="social-login"),
    path("oauth/apple/callback/", AppleSignInCallbackView.as_view(), name="apple-callback"),
    path(
        "oauth/link-account/", OAuthLinkAccountView.as_view(), name="oauth-link-account"
    ),
    path(
        "oauth/unlink-account/<str:provider>/",
        OAuthUnlinkAccountView.as_view(),
        name="oauth-unlink-account",
    ),
    path(
        "oauth/social-accounts/",
        SocialAccountsListView.as_view(),
        name="social-accounts-list",
    ),

    # ---------------------------------------------------------------------
    #   Age Verification
    # ---------------------------------------------------------------------
    path(
        "auth/verify-age/",
        VerifyAgeView.as_view(),
        name="verify-age",
    ),

    
    # ---------------------------------------------------------------------
    #   Liveness Check / Facial Verification endpoints
    # ---------------------------------------------------------------------
    path(
        "liveness/start/",
        StartLivenessCheckView.as_view(),
        name="liveness-start",
    ),
    path(
        "liveness/submit/video/",
        SubmitLivenessVideoView.as_view(),
        name="liveness-submit-video",
    ),
    path(
        "liveness/submit/images/",
        SubmitLivenessImagesView.as_view(),
        name="liveness-submit-images",
    ),
    path(
        "liveness/status/<str:session_id>/",
        LivenessCheckStatusView.as_view(),
        name="liveness-status",
    ),
    path(
        "liveness/retry/",
        RetryLivenessCheckView.as_view(),
        name="liveness-retry",
    ),
    path(
        "liveness/verification/status/",
        UserVerificationStatusView.as_view(),
        name="verification-status",
    ),


    # ---------------------------------------------------------------------
    #   Profile & Users
    # ---------------------------------------------------------------------
    path(
        "roleselection/role/",
        UserRoleSelectionView.as_view(),
        name="user-role-selection",
    ),
    path(
        "auth/<int:user_id>/profile-detail/",
        UserProfileDetailView.as_view(),
        name="user-profile-detail",
    ),
    path("users/interact/", UserInteractionView.as_view(), name="user-interaction"),
    path("users/interests/", UserInterestsView.as_view(), name="user-interests"),
    # Advanced Search and Discovery Endpoints
    # path("search/users/", UserSearchView.as_view(), name="user-search"),
    # path(
    #     "users/recommendations/",
    #     UserRecommendationsView.as_view(),
    #     name="user-recommendations",
    # ),
    # path("users/category/", CategoryFilterView.as_view(), name="category-filter"),

    # ---------------------------------------------------------------------
    #   Location Management Endpoint
    # ---------------------------------------------------------------------
    path("location/update/", LocationUpdateView.as_view(), name="location-update"),
    path("location/geocode/", AddressGeocodeView.as_view(), name="address-geocode"),
    path(
        "location/privacy/",
        LocationPrivacyUpdateView.as_view(),
        name="location-privacy",
    ),
    path(
        "location/permissions/",
        LocationPermissionsView.as_view(),
        name="location-permissions",
    ),
    path("location/history/", LocationHistoryView.as_view(), name="location-history"),
    path("location/nearby-users/", NearbyUsersView.as_view(), name="nearby-users"),
    path(
        "location/match-preferences/",
        MatchPreferencesView.as_view(),
        name="match-preferences",
    ),
    path(
        "location/profile/",
        UserLocationProfileView.as_view(),
        name="user-location-profile",
    ),
    path(
        "location/statistics/",
        LocationStatisticsView.as_view(),
        name="location-statistics",
    ),
    # Chat and Messaging Endpoints (NEW)
    # path("chat/", ChatListView.as_view(), name="chat-list"),
    # path("chat/<int:pk>/", ChatDetailView.as_view(), name="chat-detail"),
    # path(
    #     "chat/<int:chat_id>/messages/", MessageListView.as_view(), name="message-list"
    # ),
    # path(
    #     "chat/<int:chat_id>/messages/<int:pk>/",
    #     MessageDetailView.as_view(),
    #     name="message-detail",
    # ),
    # path("chat/<int:chat_id>/report/", ChatReportView.as_view(), name="chat-report"),
    # path(
    #     "chat/<int:chat_id>/messages/<int:message_id>/report/",
    #     ChatReportView.as_view(),
    #     name="message-report",
    # ),
    # path(
    #     "chat/matchmaker-intro/", MatchmakerIntroView.as_view(), name="matchmaker-intro"
    # ),
    # # Voice/Video Call Endpoints (NEW)
    # path("calls/initiate/", CallInitiateView.as_view(), name="call-initiate"),
    # path("calls/<str:call_id>/answer/", CallAnswerView.as_view(), name="call-answer"),
    # path("calls/<str:call_id>/end/", CallEndView.as_view(), name="call-end"),
    # Social Feed and Story Endpoints (NEW)
    # path(
    #     "feed/posts/<int:post_id>/report/", PostReportView.as_view(), name="post-report"
    # ),
    # path(
    #     "feed/comments/<int:comment_id>/report/",
    #     PostReportView.as_view(),
    #     name="comment-report",
    # ),
    # path("feed/search/", FeedSearchView.as_view(), name="feed-search"),
    # path("feed/suggestions/", FeedSuggestionsView.as_view(), name="feed-suggestions"),
    # # Live Session Endpoints (NEW)
    # path("live-sessions/", LiveSessionListView.as_view(), name="live-session-list"),
    # path(
    #     "live-sessions/<int:pk>/",
    #     LiveSessionDetailView.as_view(),
    #     name="live-session-detail",
    # ),
    # path(
    #     "live-sessions/<int:session_id>/join/",
    #     LiveSessionJoinView.as_view(),
    #     name="live-session-join",
    # ),
    # path(
    #     "live-sessions/<int:session_id>/leave/",
    #     LiveSessionLeaveView.as_view(),
    #     name="live-session-leave",
    # ),

    # ---------------------------------------------------------------------
    #   Social Media Handles Endpoints (NEW FROM FIGMA)
    # ---------------------------------------------------------------------
    path(
        "social-handles/", UserSocialHandleListView.as_view(), name="social-handle-list"
    ),
    path(
        "social-handles/<int:pk>/",
        UserSocialHandleDetailView.as_view(),
        name="social-handle-detail",
    ),

    # ---------------------------------------------------------------------
    #   Security Questions Endpoints (NEW FROM FIGMA)
    # ---------------------------------------------------------------------    
    path(
        "security-questions/",
        UserSecurityQuestionListView.as_view(),
        name="security-question-list",
    ),
    path(
        "security-questions/<int:pk>/",
        UserSecurityQuestionDetailView.as_view(),
        name="security-question-detail",
    ),

    # ---------------------------------------------------------------------
    #   Document Verification Endpoints (NEW FROM FIGMA)
    # --------------------------------------------------------------------- 
    path(
        "document-verification/",
        DocumentVerificationListView.as_view(),
        name="document-verification-list",
    ),
    path(
        "document-verification/<int:pk>/",
        DocumentVerificationDetailView.as_view(),
        name="document-verification-detail",
    ),

    # ---------------------------------------------------------------------
    #   Username Validation Endpoints (NEW FROM FIGMA)
    # --------------------------------------------------------------------- 
    path("username/update/", UsernameUpdateView.as_view(), name="username-update"),
    # path("username/create/", CreateUsernameView.as_view(), name="username-validate"),

    # ---------------------------------------------------------------------
    #   Subscription Plans endpoints (NEW FROM FIGMA)
    # --------------------------------------------------------------------- 
    path(
        "subscriptions/plans/",
        SubscriptionPlanListView.as_view(),
        name="subscription-plans",
    ),
    path(
        "subscriptions/", UserSubscriptionListView.as_view(), name="user-subscriptions"
    ),
    path(
        "subscriptions/<int:pk>/",
        UserSubscriptionDetailView.as_view(),
        name="user-subscription-detail",
    ),
    path(
        "subscriptions/current/",
        UserCurrentSubscriptionView.as_view(),
        name="current-subscription",
    ),
    path(
        "subscriptions/feature-access/",
        UserFeatureAccessView.as_view(),
        name="feature-access",
    ),

    # ---------------------------------------------------------------------
    #   Bondcoin and Gifting Endpoints (NEW FROM FIGMA)
    # ---------------------------------------------------------------------
    # Bondcoin package List View
    path(
        "bondcoin/packages/",
        BondcoinPackageListView.as_view(),
        name="bondcoin-packages",
    ),
    # Same ledger as wallet/ledger/; kept for app builds that still call it.
    path("bondcoin/transactions/", MyLedgerView.as_view(), name="bondcoin-transactions"),

    # Virtual Gifting Endpoints (NEW FROM FIGMA)
    path("gifts/catalog/", GiftCatalogView.as_view(), name="gift-catalog"),
    path("gifts/categories/", GiftCategoryListView.as_view(), name="gift-categories"),
    path("gifts/", VirtualGiftListView.as_view(), name="virtual-gifts"),
    path(
        "gifts/<int:pk>/", VirtualGiftDetailView.as_view(), name="virtual-gift-detail"
    ),

    # path(
    #     "bondcoin/transactions/<int:pk>/",
    #     BondcoinTransactionDetailView.as_view(),
    #     name="bondcoin-transaction-detail",
    # ),
    # path(
    #     "bondcoin/purchase/", BondcoinPurchaseView.as_view(), name="bondcoin-purchase"
    # ),

    # ---------------------------------------------------------------------
    #   Live Streaming Enhancement Endpoints (NEW FROM FIGMA)
    # ---------------------------------------------------------------------
    path("live-sessions/gifts/", LiveGiftListView.as_view(), name="live-gifts"),
    path(
        "live-sessions/join-requests/",
        LiveJoinRequestListView.as_view(),
        name="live-join-requests",
    ),
    path(
        "live-sessions/join-requests/<int:pk>/",
        LiveJoinRequestDetailView.as_view(),
        name="live-join-request-detail",
    ),
    path(
        "live-sessions/join-requests/<int:pk>/manage/",
        LiveJoinRequestManageView.as_view(),
        name="live-join-request-manage",
    ),
    path(
        "live-sessions/<int:session_id>/gifters/",
        LiveSessionGiftersView.as_view(),
        name="live-session-gifters",
    ),

    # ---------------------------------------------------------------------
    #   Payment Processing endpoints
    # ---------------------------------------------------------------------
    path("payments/methods/", PaymentMethodListView.as_view(), name="payment-methods"),
    path(
        "payments/transactions/",
        PaymentTransactionListView.as_view(),
        name="payment-transactions",
    ),
    path(
        "payments/transactions/<int:pk>/",
        PaymentTransactionDetailView.as_view(),
        name="payment-transaction-detail",
    ),
    # payments/process/, payments/webhooks/ and payments/refund/ were a payment
    # simulator that granted subscriptions without charging. Removed; store
    # purchases are verified with Apple / Google by the iap/ endpoints.



    # Firebase Integration Endpoints
    # path("firebase/login/", FirebaseLoginView.as_view(), name="firebase-login"),
    # path(
    #     "firebase/profile/", FirebaseUserProfileView.as_view(), name="firebase-profile"
    # ),
    # path("firebase/match/", FirebaseMatchView.as_view(), name="firebase-match"),
    # path(
    #     "firebase/matches/", FirebaseMatchesListView.as_view(), name="firebase-matches"
    # ),
    # path(
    #     "firebase/notify/",
    #     FirebasePushNotificationView.as_view(),
    #     name="firebase-notify",
    # ),


    # ---------------------------------------------------------------------
    #   Admin Bondmaker
    # ---------------------------------------------------------------------
    path(
        "admin/bondmakers/review/<int:verification_id>/",
        AdminBondmakerReviewView.as_view(),
        name="bondmaker-review",
    ),
    path(
        "admin/bondmakers/pending_list/",
        AdminPendingBondmakersView.as_view(),
        name="bondmaker-pennding_list",
    ),
    path("user/role-status/", UserRoleStatusView.as_view(), name="role_status"),
    path("onboarding/state/", onboarding_views.OnboardingStateView.as_view(), name="onboarding-state"),
    path("bondmaker/application/", onboarding_views.MyApplicationView.as_view(), name="my-bondmaker-application"),
    path(
        "onboarding/bondmaker-agreement/",
        onboarding_views.BondmakerAgreementView.as_view(),
        name="bondmaker-agreement",
    ),
    path(
        "admin/bondmakers/",
        AdminBondmakerListView.as_view(),
        name="admin-bondmaker-list",
    ),
    path(
        "admin/bondmakers/pending/<int:id>/",
        AdminPendingBondmakerDetailView.as_view(),
    ),

    # bondmaker Stats
    path("admin/bondmakers/stats/", AdminBondmakerStatsView.as_view()),
    # List all public bondmakers
    path(
        "bondmaker/list/",
        PublicBondmakerListView.as_view(),
        name="public-bondmaker-list",
    ),
    # Retrieve a single bondmaker profile by ID
    path(
        "bondmaker/<int:pk>/",
        BondmakerProfileDetailView.as_view(),
        name="bondmaker-profile-detail",
    ),
    # The profile page love seekers see
    path("bondmaker/<int:pk>/public/", BondmakerProfilePageView.as_view(), name="bondmaker-profile-page"),
    path("bondmaker/<int:pk>/live-profiles/", BondmakerLiveProfilesView.as_view(), name="bondmaker-live-profiles"),
    path("bondmaker/<int:pk>/report/", ReportBondmakerView.as_view(), name="report-bondmaker"),
    path(
        "bondmaker/by-username/<str:username>/",
        BondmakerByUsernameView.as_view(),
        name="bondmaker-by-username",
    ),
    # bondmaker Profile UpdateView
    path(
        "bondmaker/profile/update/",
        BondmakerProfileUpdateView.as_view(),
        name="bondmaker-profile-update",
    ),
    path(
        "bondmaker/subscribe/",
        SubscribeBondmakerView.as_view(),
        name="subscribe-bondmaker",
    ),
    # Follow / unfollow (free) and follow status
    path("bondmaker/follow/", SubscribeToggleView.as_view(), name="follow-toggle"),
    path("bondmaker/following/", FollowingListView.as_view(), name="following-list"),
    path(
        "bondmaker/unsubscribe/<int:subscription_id>/",
        EndBondmakerSubscriptionView.as_view(),
        name="end-subscription",
    ),
    # List all users subscribed to all bondmaker
    path(
        "users/subscribed/",
        AllSubscribedUsersListView.as_view(),
        name="all-subscribed-users",
    ),
    # List all users subscribed to the logged-in bondmaker
    path(
        "bondmaker/subscribed-users/",
        SubscribedUsersForBondmakerView.as_view(),
        name="bondmaker-subscribed-users",
    ),
    # BONDMAKER MATCH SUGGESTION VIEW
    path(
        "bondmaker/suggest-match/",
        BondmakerSuggestionView.as_view(),
        name="match_suggest",
    ),
    # Start / set visibility with a bondmaker
    path(
        "visibility/",
        SetVisibilityView.as_view(),
        name="set-visibility",
    ),
    #  Bondmaker approves/rejects
    path(
        "visibility/<int:pk>/approve/reject",
        ApproveVisibilityView.as_view(),
        name="approve-visibility",
    ),
    # The seeker's visibilities, renewing and ending one
    path("visibility/mine/", MyVisibilityListView.as_view(), name="my-visibility"),
    path("visibility/<int:pk>/renew/", RenewVisibilityView.as_view(), name="renew-visibility"),
    path("visibility/<int:pk>/end/", EndVisibilityView.as_view(), name="end-visibility"),


    # ---------------------------------------------------------------------
    #   Visibility endpoints
    # ---------------------------------------------------------------------

    # pending Visibility reqest List for bondmaker
    path(
        "visibility/pending/",
        PendingVisibilityListView.as_view(),
        name="pending-visibility-list",
    ),
    # Visibility Stautus View
    path(
        "visibility/status/",
        VisibilityStatusView.as_view(),
        name="visibility_status",
    ),
    # Public users (visible to everyone)
    path(
        "visibility/public/list/",
        GlobalPublicUsersListView.as_view(),
        name="public-users-list",
    ),
    # Private users for the logged-in bondmaker
    path(
        "visibility/private_list/",
        PrivateUsersForBondmakerListView.as_view(),
        name="private-users-list",
    ),

    # ---------------------------------------------------------------------
    #   Bondcoin Wallet
    # ---------------------------------------------------------------------
    # Bondcoin Wallet
    path("wallet/", MyWalletView.as_view(), name="my-wallet"),
    path("wallet/ledger/", MyLedgerView.as_view(), name="my-ledger"),
    path("wallet/withdrawals/", withdrawal_views.WithdrawalListCreateView.as_view(), name="withdrawals"),
    path("wallet/withdrawals/overview/", withdrawal_views.WithdrawalOverviewView.as_view(), name="withdrawal-overview"),
    path("wallet/withdrawals/<int:pk>/cancel/", withdrawal_views.CancelWithdrawalView.as_view(), name="withdrawal-cancel"),
    path("auth/2fa/", withdrawal_views.TwoFactorStatusView.as_view(), name="two-factor"),
    path("auth/2fa/setup/", withdrawal_views.TwoFactorSetupView.as_view(), name="two-factor-setup"),
    path("auth/2fa/confirm/", withdrawal_views.TwoFactorConfirmView.as_view(), name="two-factor-confirm"),
    path("auth/2fa/disable/", withdrawal_views.TwoFactorDisableView.as_view(), name="two-factor-disable"),


    # ---------------------------------------------------------------------
    #   Match Request
    # ---------------------------------------------------------------------
    path(
        "match-request/",
        MatchRequestCreateView.as_view(),
        name="create-match-request",
    ),
    path("match-requests/sent/", SentLikesView.as_view(), name="sent-likes"),
    path(
        "match-requests/queue/",
        MatchQueueView.as_view(),
        name="match-queue",
    ),
    path(
        "match-requests/<int:match_request_id>/action/",
        BondmakerMatchActionView.as_view(),
        name="bondmaker-match-action",
    ),


    # ---------------------------------------------------------------------
    #   Purchase coins
    # ---------------------------------------------------------------------
    # In-app purchases (App Store + Google Play, verified by this server)
    path("iap/config/", iap_views.StoreConfigView.as_view(), name="iap-config"),
    path("iap/purchases/", iap_views.PurchaseHistoryView.as_view(), name="iap-purchases"),
    path("iap/purchases/verify/", iap_views.VerifyPurchaseView.as_view(), name="iap-verify"),
    path("iap/purchases/sync/", iap_views.SyncPurchasesView.as_view(), name="iap-sync"),
    path("webhooks/apple/", iap_views.AppleNotificationView.as_view(), name="apple-notifications"),
    path("webhooks/google/", iap_views.GoogleNotificationView.as_view(), name="google-notifications"),
    path("wallet/send-gift/", SendGiftView.as_view(), name="send-gift"),
    path("wallet/convert-gift/", ConvertGiftView.as_view(), name="convert-gift"),
    path("wallet/gifts/redeemable/", RedeemableGiftsView.as_view(), name="redeemable-gifts"),
    path("wallet/gifts/redeem/", RedeemGiftsView.as_view(), name="redeem-gifts"),
    path("wallet/gifts/received/", ReceivedGiftListView.as_view(), name="received-gifts"),


    # Swipe View
    path("auth/swipe-deck/", UserSwipeDeckView.as_view(), name="user-swipe-deck"),
    path("users/explore/", ExploreUsersView.as_view(), name="users-explore"),
    path("users/recommended/", RecommendedProfilesView.as_view(), name="recommended-profiles"),
    path("users/<int:pk>/public/", SeekerPublicProfileView.as_view(), name="seeker-public-profile"),
    path("users/<int:pk>/report/", ReportSeekerView.as_view(), name="report-seeker"),


    # List of Pending Request to each Bondmaker
    path(
        "pending/matches_Request/List/",
        BondmakerPendingMatchListView.as_view(),
        name="bondmaker-pending-matches",
    ),
    path(
        "bondmakers/search/",
        BondmakerSearchView.as_view(),
        name="bondmaker-search",
    ),
    # Set bondmaker specialisations
    path(
        "bondmaker/specialisation/",
        BondmakerSpecialisationView.as_view(),
        name="set-bondmaker-specialisation",
    ),
    path(
        "bondmaker/specialisations/categories/",
        SpecialisationCategoryListView.as_view(),
        name="specialisation-categories",
    ),
    # Bondmaker dashboard
    path("bondmaker/daily-tasks/", daily_task_views.DailyTasksView.as_view(), name="daily-tasks"),
    path(
        "bondmaker/daily-tasks/profile-reviewed/",
        daily_task_views.ProfileReviewedView.as_view(),
        name="daily-tasks-profile-reviewed",
    ),
    path(
        "bondmaker/daily-tasks/invite-shared/",
        daily_task_views.InviteSharedView.as_view(),
        name="daily-tasks-invite-shared",
    ),
    path(
        "bondmaker/dashboard/",
        BondmakerDashboardView.as_view(),
        name="bondmaker-dashboard",
    ),
    path("bondmaker/badges/", BondmakerBadgesView.as_view(), name="bondmaker-badges"),
    path(
        "bondmaker/analytics/",
        BondmakerAnalyticsView.as_view(),
        name="bondmaker-dashboard",
    ),
    # Bondmaker leaderboard
    path(
        "bondmaker/leaderboard/",
        BondmakersLeaderboardView.as_view(),
        name="bondmaker-leaderboard",
    ),
    # List View For Matched_User for Users
    path(
        "matches/for-users/",
        UserMatchedListView.as_view(),
        name="user-matched-list",
    ),
    # Bondmaker: list accepted matches under them
    path(
        "bondmaker/matches/",
        BondmakerAcceptedMatchesView.as_view(),
        name="bondmaker-accepted-matches",
    ),
    # Pending Match Request list for user
    path(
        "user-match/pending-requests/",
        IncomingPendingMatchListView.as_view(),
        name="incoming-pending-matches",
    ),
    # suggested matches View from bondmaker
    path("suggest/match-list/", SuggestedMatchView.as_view(), name="suggested-match"),
    path("suggestions/<int:pk>/like/", LikeSuggestionView.as_view(), name="like-suggestion"),
    path("suggestions/<int:pk>/pass/", PassSuggestionView.as_view(), name="pass-suggestion"),
    # Bondmaker Explore and the client picker for suggestions
    path("bondmaker/explore/", BondmakerExploreView.as_view(), name="bondmaker-explore"),
    path("bondmaker/health/", health_views.MyHealthView.as_view(), name="my-health"),
    path("bondmaker/clients/", BondmakerClientsView.as_view(), name="bondmaker-clients"),
    # ---------------------------
    # BondCircle Management
    # ---------------------------
    path(
        "bondcircle/",
        BondCircleListView.as_view(),
        name="bondcircle-list",
    ),
    path(
        "bondcircle/create/", BondCircleCreateView.as_view(), name="bondcircle-create"
    ),
    path(
        "bondcircle/<int:circle_id>/add-members/",
        AddBondCircleMembersView.as_view(),
        name="bondcircle-add-members",
    ),
    # ---------------------------
    # Circle Posts
    # ---------------------------
    path(
        "bondcircle/<int:circle_id>/posts/",
        BondCirclePostCreateView.as_view(),
        name="bondcircle-post-create",
    ),
    path(
        "bondcircle/<int:circle_id>/feed/",
        BondCircleFeedView.as_view(),
        name="bondcircle-feed",
    ),
    # ---------------------------
    # Post Interactions
    # ---------------------------
    path(
        "bondcircle/posts/toggle-like/",
        TogglePostLikeView.as_view(),
        name="bondcircle-post-toggle-like",
    ),
    path(
        "bond-circle/posts/<int:post_id>/comments/",
        CreateCommentView.as_view(),
        name="create-bond-circle-comment",
    ),
    # Matched Chats
    path("chats/", ChatListView.as_view(), name="chat-list"),
    path("support/chat/", support_views.SupportChatView.as_view(), name="support-chat"),
    path("chats/create/", CreateChatView.as_view(), name="chat-create"),
    path("chats/<int:pk>/", ChatDetailView.as_view(), name="chat-detail"),
    path("chats/<int:chat_id>/send/", SendMessageView.as_view(), name="chat-send"),
    path("chats/<int:chat_id>/sync/", ChatSyncView.as_view(), name="chat-sync"),
    path("chats/<int:chat_id>/read/", ChatMarkReadView.as_view(), name="chat-read"),
    path("chats/<int:chat_id>/typing/", ChatTypingView.as_view(), name="chat-typing"),
    path("chats/<int:chat_id>/clear/", ChatClearView.as_view(), name="chat-clear"),
    path("chats/<int:chat_id>/exit-match/", ChatExitMatchView.as_view(), name="chat-exit-match"),
    path("chats/<int:chat_id>/report/", ChatReportView.as_view(), name="chat-report"),
    path("chats/<int:chat_id>/messages/", ChatMessagesView.as_view(), name="chat-messages"),
    path(
        "chats/<int:chat_id>/messages/<int:message_id>/",
        MessageDetailView.as_view(),
        name="message-detail"
    ),

    # ViewSet for Post, Story for BondStory
    path("", include(router.urls)),
    path("", include(posts_router.urls)),

    # Private R2 uploads
    path("media/uploads/", MediaUploadCreateView.as_view(), name="media-upload-create"),
    path(
        "media/uploads/<uuid:upload_id>/complete/",
        MediaUploadCompleteView.as_view(),
        name="media-upload-complete",
    ),
    path(
        "media/uploads/<uuid:upload_id>/",
        MediaUploadDetailView.as_view(),
        name="media-upload-detail",
    ),

    path("selfie/submit/", SelfieSubmissionView.as_view()),
    path("selfie/", UserSelfieListView.as_view()),

    # ============== Activity Feeds ==================
    path("activity/", ActivityFeedView.as_view(), name="activity-feed"),
    path("activity/<uuid:pk>/", ActivityDeleteView.as_view(), name="activity-delete"),
]
