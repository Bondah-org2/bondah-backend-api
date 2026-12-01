import uuid

from django.db import models

from dating.models.users import User


class Activity(models.Model):
    ACTIVITY_ACTIONS = (
        ("profile_viewed", "Profile View"),
        ("match_made", "Match Made"),
        ("match_accepted", "Match Accepted"),
        ("match_rejected", "Match Rejected"),
        ("match_cancelled", "Match Cancelled"),
        ("match_expired", "Match Expired"),
        ("match_updated", "Match Updated"),
        ("match_deleted", "Match Deleted"),
        ("gift_sent", "Gift Sent"),
        ("post_like", "Post Liked"),
        ("post_comment", "Post Comment"),
        ("comment_like", "Comment Liked"),
        ("match_suggestion", "Match Suggestion"),
        ("visibility_ending", "Visibility Ending"),
        ("visibility_ended", "Visibility Ended"),
        ("match_request", "Match Request"),
        ("visibility_request", "Visibility Request"),
        ("new_follower", "New Follower"),
        ("level_unlocked", "Level Unlocked"),
    )
    BOND_STORY_ACTIONS = ("post_like", "post_comment", "comment_like")
    # Everything on the Updates screen (each one is also pushed).
    UPDATE_ACTIONS = BOND_STORY_ACTIONS + ("match_suggestion", "visibility_ending", "visibility_ended")
    # The bondmaker Activity Feed (dashboard and its full page).
    BONDMAKER_FEED_ACTIONS = BOND_STORY_ACTIONS + (
        "match_request", "visibility_request", "new_follower", "match_made",
        "level_unlocked", "gift_sent", "profile_viewed",
    )
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, null=False, blank=False)
    actor = models.ForeignKey(
        User, null=False, on_delete=models.CASCADE, related_name="activities_done"
    )
    recipient = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="activities_received",
    )
    action = models.CharField(max_length=50, choices=ACTIVITY_ACTIONS, null=False, blank=False)
    metadata = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Activity"
        verbose_name_plural = "Activities"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["recipient", "created_at"], name="idx_recipient_created_at"),
        ]

    def __str__(self):
        recipient_name = self.recipient.username if self.recipient else "nobody"
        return f"{self.actor.username} {self.action} {recipient_name}"

    def render_message(self):
        actor_name = self.actor.name or self.actor.username
        metadata = self.metadata or {}

        if self.action == "profile_viewed":
            return f"{actor_name} viewed your profile"
        if self.action == "match_made":
            return (
                f"You matched {metadata.get('user1_name')} "
                f"and {metadata.get('user2_name')}"
            )
        if self.action == "match_rejected":
            return "Your match request was rejected"
        if self.action == "gift_sent":
            return f"{actor_name} sent you a {metadata.get('gift_name', 'gift')}"
        if self.action == "post_like":
            return f"{actor_name} liked your post"
        if self.action == "post_comment":
            return f"{actor_name} commented on your post"
        if self.action == "comment_like":
            on = metadata.get("post_author_name")
            return f"{actor_name} liked your comment on {on}'s post" if on else f"{actor_name} liked your comment"
        if self.action == "match_suggestion":
            suggested = metadata.get("suggested_name")
            return f"{actor_name} suggested {suggested} for you" if suggested else f"{actor_name} suggested someone for you"
        if self.action == "visibility_ending":
            days = max(1, int(metadata.get("days") or 1))
            return f"Your visibility with {actor_name} ends in {days} day{'s' if days != 1 else ''}. Renew to stay visible."
        if self.action == "visibility_ended":
            return f"Your visibility with {actor_name} has ended. Renew to be seen again."
        return self.get_action_display()
    
