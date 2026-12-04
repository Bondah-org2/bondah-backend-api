from django.core.management.base import BaseCommand

from dating.models import MediaUpload
from dating.services import media_previews


class Command(BaseCommand):
    help = "Make the missing small copies and blurs of photos uploaded before previews existed. Safe to run again."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=None, help="Stop after this many photos")

    def handle(self, *args, **options):
        uploads = MediaUpload.objects.filter(
            purpose__in=media_previews.PREVIEW_EDGE, status="ready", preview_key=""
        ).order_by("-created_at")
        if options["limit"]:
            uploads = uploads[: options["limit"]]
        made = skipped = 0
        for upload in uploads.iterator():
            try:
                done = media_previews.make_preview(upload)
            except Exception as exc:
                self.stderr.write(f"{upload.pk}: {exc}")
                done = False
            made, skipped = made + done, skipped + (not done)
        self.stdout.write(f"Made {made}, skipped {skipped}")
