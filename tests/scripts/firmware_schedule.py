"""Read a fresh firmware Beat schedule without inheriting deployment intervals."""

import json
import os
import runpy

for name in (
    "OPENWISP_FIRMWARE_UPGRADER_CHECK_PENDING_FREQUENCY",
    "OPENWISP_FIRMWARE_UPGRADER_REMINDER_FREQUENCY",
    "OPENWISP_FIRMWARE_UPGRADER_SCHEDULED_UPGRADE_FREQUENCY",
):
    os.environ.pop(name, None)
os.environ.update(json.loads(os.environ["TEST_FIRMWARE_SCHEDULE"]))
# Django startup already imported Celery, so reload the source after setting overrides.
app = runpy.run_path("openwisp/celery.py")["app"]
print(
    json.dumps(
        {
            entry["task"]: entry["schedule"].total_seconds()
            for entry in app.conf.beat_schedule.values()
            if entry["task"].startswith("openwisp_firmware_upgrader.")
        }
    )
)
