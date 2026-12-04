"""The bondmaker's chat with Team Bondah, and the admin inbox that answers it."""

from functools import partial

from django.db import transaction
from django.db.models import F, OuterRef, Q, Subquery
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import generics, serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from ..models import Message, SupportThread
from ..pagination import ActivityFeedPagination
from ..permissions import BONDMAKERS_ONLY, CanViewReports
from ..services import chat_service, support_service
from .chat import _queue_chat_push


@extend_schema(tags=["Chat"], request=None)
class SupportChatView(APIView):
    """POST: my chat with Team Bondah, created on first use. Answers {"chat_id": n}.

    Approved bondmakers only, also before signing the agreement or while
    restricted: that is when they need help. The messages use the chats/ endpoints.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not request.user.is_matchmaker:
            return Response(BONDMAKERS_ONLY, status=status.HTTP_403_FORBIDDEN)
        return Response({"chat_id": support_service.open_thread(request.user).chat_id})


# ------------------------------------------------------------------ admin


class SupportUserSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    email = serializers.EmailField()
    country = serializers.CharField(allow_null=True)
    profile_picture = serializers.CharField(allow_null=True)
    status = serializers.CharField()


class SupportThreadSerializer(serializers.ModelSerializer):
    user = SupportUserSerializer(read_only=True)
    last_message_at = serializers.DateTimeField(source="chat.last_message_at", read_only=True)
    last_message = serializers.SerializerMethodField()

    class Meta:
        model = SupportThread
        fields = ["id", "user", "status", "waiting_since", "last_message_at", "last_message"]

    def get_last_message(self, obj) -> str:
        text = getattr(obj, "last_content", None)
        if text:
            return text[:140]
        return (getattr(obj, "last_type", None) or "").replace("_", " ")


class SupportMessageSerializer(serializers.ModelSerializer):
    from_team = serializers.SerializerMethodField()
    written_by = serializers.SerializerMethodField()

    class Meta:
        model = Message
        fields = [
            "id", "seq", "from_team", "written_by", "message_type", "content", "image_url", "video_url",
            "voice_note_url", "voice_note_duration", "is_edited", "is_deleted", "timestamp",
        ]

    def get_from_team(self, obj) -> bool:
        return obj.sender_id != self.context["thread"].user_id

    def get_written_by(self, obj) -> str | None:
        """The team member behind a Team Bondah message."""
        reply = getattr(obj, "support_reply", None)
        if reply is None or reply.admin is None:
            return None
        return reply.admin.name or reply.admin.email


class SupportReplyInputSerializer(serializers.Serializer):
    content = serializers.CharField(max_length=4000)
    last_seen_seq = serializers.IntegerField(required=False, min_value=0)
    client_message_id = serializers.UUIDField(required=False)


class SupportStatusInputSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=["open", "resolved"])


def _threads():
    # A thread opened but never written in is nothing to answer
    return SupportThread.objects.filter(chat__last_message_at__isnull=False).select_related("user", "chat")


@extend_schema(tags=["Admin"])
class AdminSupportListView(generics.ListAPIView):
    """Support threads. ?status=waiting (default, longest wait first) | open | resolved | all &search="""

    permission_classes = [CanViewReports]
    serializer_class = SupportThreadSerializer
    pagination_class = ActivityFeedPagination

    def get_queryset(self):
        params = self.request.query_params
        last = Message.objects.filter(chat=OuterRef("chat"), is_deleted=False).order_by("-seq")
        qs = _threads().annotate(
            last_content=Subquery(last.values("content")[:1]), last_type=Subquery(last.values("message_type")[:1])
        )
        wanted = params.get("status") or "waiting"
        if wanted == "waiting":
            qs = qs.filter(waiting_since__isnull=False)
        elif wanted in ("open", "resolved"):
            qs = qs.filter(status=wanted)
        search = (params.get("search") or "").strip()
        if search:
            qs = qs.filter(Q(user__name__icontains=search) | Q(user__email__icontains=search))
        if wanted == "waiting":
            return qs.order_by("waiting_since", "id")
        return qs.order_by(F("chat__last_message_at").desc(), "-id")


@extend_schema(tags=["Admin"])
class AdminSupportStatsView(APIView):
    permission_classes = [CanViewReports]

    def get(self, request):
        return Response({"waiting": SupportThread.objects.filter(waiting_since__isnull=False).count()})


@extend_schema(tags=["Admin"], responses=SupportMessageSerializer(many=True))
class AdminSupportMessagesView(APIView):
    """One thread with a page of messages, oldest first. ?before_seq= for older ones."""

    permission_classes = [CanViewReports]

    def get(self, request, pk):
        thread = get_object_or_404(_threads(), pk=pk)
        rows, has_more = chat_service.history(
            thread.chat, support_service.team_user(), before_seq=request.query_params.get("before_seq")
        )
        written = Message.objects.select_related("support_reply__admin").in_bulk([m.id for m in rows])
        return Response(
            {
                "thread": SupportThreadSerializer(thread).data,
                "results": SupportMessageSerializer(
                    [written[m.id] for m in rows], many=True, context={"thread": thread}
                ).data,
                "has_more": has_more,
            }
        )


@extend_schema(tags=["Admin"], request=SupportReplyInputSerializer, responses=SupportMessageSerializer)
class AdminSupportReplyView(APIView):
    """Answer as Team Bondah. The bondmaker gets a push; only the team sees who wrote it."""

    permission_classes = [CanViewReports]

    def post(self, request, pk):
        thread = get_object_or_404(SupportThread, pk=pk)
        body = SupportReplyInputSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        try:
            message, created = support_service.reply(thread, admin=request.user, **body.validated_data)
        except chat_service.ClientMessageIdConflict:
            return Response(
                {"detail": "This message id was already used in another chat."}, status=status.HTTP_409_CONFLICT
            )
        if created:
            transaction.on_commit(partial(_queue_chat_push, message.id))
        return Response(
            SupportMessageSerializer(message, context={"thread": thread}).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


@extend_schema(tags=["Admin"], request=SupportStatusInputSerializer, responses=SupportThreadSerializer)
class AdminSupportStatusView(APIView):
    """Mark a thread resolved, or open it again."""

    permission_classes = [CanViewReports]

    def post(self, request, pk):
        thread = get_object_or_404(_threads(), pk=pk)
        body = SupportStatusInputSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        support_service.set_status(thread, body.validated_data["status"])
        return Response(SupportThreadSerializer(thread).data)
