"""Test suite for the dating app.

Run with:  python manage.py test --settings=config.settings.test
"""

from django.contrib.auth import get_user_model
from django.db.models.signals import post_save


def _sign_agreement_for_test_bondmakers(sender, instance, **kwargs):
    """Tests create approved bondmakers directly; they sign the current
    Bondmaker Agreement too, as a real bondmaker must before acting. Tests of
    the agreement gate itself delete the acceptance first."""
    if not instance.is_matchmaker:
        return
    from dating.models import BondmakerAgreementAcceptance
    from dating.services.onboarding_service import BONDMAKER_AGREEMENT_VERSION

    BondmakerAgreementAcceptance.objects.get_or_create(user=instance, version=BONDMAKER_AGREEMENT_VERSION)


post_save.connect(
    _sign_agreement_for_test_bondmakers,
    sender=get_user_model(),
    dispatch_uid="tests-sign-bondmaker-agreement",
)
