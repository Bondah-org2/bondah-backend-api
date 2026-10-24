"""
Security PIN, removed in Phase 12 (authentication).

The PIN could be set through auth/security-pin/setup/ but nothing ever checked
it, and withdrawals are already protected by the authenticator app. The table
is dropped by migration 0083. Kept here for reference only; not imported.
"""

# ---------------------------------------------------------------- model
# class SecurityPin(models.Model):
#     user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="security_pin")
#     pin_hash = models.CharField(max_length=128)
#     created_at = models.DateTimeField(auto_now_add=True)
#     updated_at = models.DateTimeField(auto_now=True)
#
#     def set_pin(self, raw_pin):
#         self.pin_hash = make_password(raw_pin)
#
#     def check_pin(self, raw_pin):
#         return check_password(raw_pin, self.pin_hash)
#
#     @staticmethod
#     def generate_pin():
#         return "".join(random.choices(string.digits, k=6))


# ----------------------------------------------------------- serializer
# class SecurityPinSetupSerializer(serializers.Serializer):
#     pin = serializers.CharField(min_length=4, max_length=4)
#     confirm_pin = serializers.CharField(min_length=4, max_length=4)
#
#     def validate(self, attrs):
#         pin = attrs.get("pin")
#         confirm_pin = attrs.get("confirm_pin")
#         if not pin.isdigit():
#             raise serializers.ValidationError({"pin": "PIN must be exactly 4 digits."})
#         if pin != confirm_pin:
#             raise serializers.ValidationError({"confirm_pin": "PINs do not match."})
#         return attrs
#
#     def save(self, **kwargs):
#         user = self.context["request"].user
#         security_pin, _ = SecurityPin.objects.get_or_create(user=user)
#         security_pin.set_pin(self.validated_data["pin"])
#         security_pin.save()
#         return security_pin


# ----------------------------------------------------------------- view
# class SecurityPinSetupView(generics.GenericAPIView):
#     permission_classes = [IsAuthenticated]
#     serializer_class = SecurityPinSetupSerializer
#
#     def post(self, request):
#         serializer = self.get_serializer(data=request.data, context={"request": request})
#         serializer.is_valid(raise_exception=True)
#         serializer.save()
#         return Response({"message": "PIN set successfully.", "status": "success"}, status=status.HTTP_200_OK)


# ---------------------------------------------------------------- admin
# @admin.register(SecurityPin)
# class SecurityPinAdmin(admin.ModelAdmin):
#     list_display = ("id", "user", "created_at", "updated_at")
#     search_fields = ("user__email",)


# ------------------------------------------------------------------ url
# path("auth/security-pin/setup/", SecurityPinSetupView.as_view(), name="security-pin-setup"),
