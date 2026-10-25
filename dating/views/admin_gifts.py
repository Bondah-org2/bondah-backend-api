"""Admin panel (Bondah-Admin-System) endpoints for the gift catalog.

Principal admin only. Prices, availability, order and images change here; the
app picks them up on its next catalog fetch. Sent gifts keep the price they
were paid at (GiftTransaction.total_cost), so edits never touch history.
"""

from django.db.models import Count
from drf_spectacular.utils import extend_schema
from rest_framework import generics, serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from ..models import GiftCategory, VirtualGift
from ..permissions import IsPrincipalAdmin
from ..serializers import AdminGiftSerializer


class AdminGiftCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = GiftCategory
        fields = ["id", "name", "display_name", "is_active", "sort_order"]
        read_only_fields = ["id", "name"]


def _gifts_with_counts():
    return VirtualGift.objects.select_related("category").annotate(
        times_sent=Count("gifttransaction")
    )


@extend_schema(tags=["Admin Gifts"])
class AdminGiftCategoryListView(APIView):
    """The gift tabs in order, for grouping and the category picker."""

    permission_classes = [IsPrincipalAdmin]

    def get(self, request):
        categories = GiftCategory.objects.order_by("sort_order", "id")
        return Response(AdminGiftCategorySerializer(categories, many=True).data)


@extend_schema(tags=["Admin Gifts"])
class AdminGiftListCreateView(generics.ListCreateAPIView):
    """Every gift, active or not, in app order. ?category=<id> to narrow."""

    permission_classes = [IsPrincipalAdmin]
    serializer_class = AdminGiftSerializer
    # The catalog is a few dozen rows; the admin page shows it all at once.
    pagination_class = None

    def get_queryset(self):
        qs = _gifts_with_counts().order_by("category__sort_order", "sort_order", "cost_bondcoins", "id")
        category = self.request.query_params.get("category")
        if category and category.isdigit():
            qs = qs.filter(category_id=int(category))
        return qs


@extend_schema(tags=["Admin Gifts"])
class AdminGiftDetailView(generics.RetrieveUpdateAPIView):
    """Edit one gift. Gifts are switched off with is_active, never deleted,
    because sent gifts point at them."""

    permission_classes = [IsPrincipalAdmin]
    serializer_class = AdminGiftSerializer
    http_method_names = ["get", "patch", "options"]

    def get_queryset(self):
        return _gifts_with_counts()
