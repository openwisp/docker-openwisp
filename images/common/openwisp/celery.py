import os

from celery import Celery
from celery.schedules import crontab
from django.utils.timezone import timedelta
from openwisp.utils import env_bool

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "openwisp.settings")

(
    radius_schedule,
    users_schedule,
    topology_schedule,
    monitoring_schedule,
    metric_collection_schedule,
) = (
    {},
    {},
    {},
    {},
    {},
)
firmware_schedule = {}
task_routes = {}

if env_bool(os.environ.get("USE_OPENWISP_CELERY_NETWORK")):
    task_routes["openwisp_controller.connection.tasks.*"] = {"queue": "network"}

if env_bool(os.environ.get("USE_OPENWISP_MONITORING")):
    monitoring_schedule = {
        "run_checks": {
            "task": "openwisp_monitoring.check.tasks.run_checks",
            "schedule": timedelta(minutes=5),
        },
    }
    if env_bool(os.environ.get("USE_OPENWISP_CELERY_MONITORING")):
        task_routes["openwisp_monitoring.check.tasks.perform_check"] = {
            "queue": "monitoring_checks"
        }
        task_routes["openwisp_monitoring.monitoring.tasks.*"] = {"queue": "monitoring"}

if env_bool(os.environ.get("USE_OPENWISP_FIRMWARE")) and env_bool(
    os.environ.get("USE_OPENWISP_CELERY_FIRMWARE")
):
    task_routes["openwisp_firmware_upgrader.tasks.upgrade_firmware"] = {
        "queue": "firmware_upgrader"
    }
    task_routes["openwisp_firmware_upgrader.tasks.batch_upgrade_operation"] = {
        "queue": "firmware_upgrader"
    }
    check_pending_minutes = int(
        os.environ.get("OPENWISP_FIRMWARE_UPGRADER_CHECK_PENDING_FREQUENCY", "10")
    )
    reminder_scan_minutes = int(
        os.environ.get("OPENWISP_FIRMWARE_UPGRADER_REMINDER_FREQUENCY", "10080")
    )
    execute_scheduled_minutes = int(
        os.environ.get("OPENWISP_FIRMWARE_UPGRADER_SCHEDULED_UPGRADE_FREQUENCY", "1")
    )
    # Non-positive intervals are always due in Beat and can flood the queues.
    for name, minutes in (
        (
            "OPENWISP_FIRMWARE_UPGRADER_CHECK_PENDING_FREQUENCY",
            check_pending_minutes,
        ),
        ("OPENWISP_FIRMWARE_UPGRADER_REMINDER_FREQUENCY", reminder_scan_minutes),
        (
            "OPENWISP_FIRMWARE_UPGRADER_SCHEDULED_UPGRADE_FREQUENCY",
            execute_scheduled_minutes,
        ),
    ):
        if minutes <= 0:
            raise ValueError(f"{name} must be a positive integer")
    firmware_schedule = {
        "check_pending_upgrades": {
            "task": "openwisp_firmware_upgrader.tasks.check_pending_upgrades",
            "schedule": timedelta(minutes=check_pending_minutes),
        },
        "send_pending_upgrade_reminders": {
            "task": "openwisp_firmware_upgrader.tasks.send_pending_upgrade_reminders",
            "schedule": timedelta(minutes=reminder_scan_minutes),
        },
        "execute_scheduled_upgrades": {
            "task": "openwisp_firmware_upgrader.tasks.execute_scheduled_upgrades",
            "schedule": timedelta(minutes=execute_scheduled_minutes),
        },
    }

if env_bool(os.environ.get("USE_OPENWISP_RADIUS")):
    radius_schedule = {
        "radius-periodic-tasks": {
            "task": "openwisp.tasks.radius_tasks",
            "schedule": crontab(minute=30, hour=3),
            "args": (),
        },
    }

# User expiration is owned by OpenWISP Users, so these tasks do not depend on RADIUS.
users_schedule = {
    "deactivate-expired-users": {
        "task": "openwisp_users.tasks.deactivate_expired_users",
        "schedule": crontab(minute=1, hour=0),
    },
    "expiration-reminder-email": {
        "task": "openwisp_users.tasks.expiration_reminder_email",
        "schedule": crontab(minute=3, hour=0),
    },
}

if env_bool(os.environ.get("USE_OPENWISP_TOPOLOGY")):
    topology_schedule = {
        "topology-snapshot-tasks": {
            "task": "openwisp.tasks.save_snapshot",
            "schedule": crontab(minute=45, hour=23),
            "args": (),
        },
        "topology-periodic-tasks": {
            "task": "openwisp.tasks.update_topology",
            "schedule": crontab(minute="*/5"),
            "args": (),
        },
    }

if env_bool(
    os.environ.get(
        "METRIC_COLLECTION",
        "False" if env_bool(os.environ.get("DEV_MODE", "False")) else "True",
    )
):
    metric_collection_schedule = {
        "send_usage_metrics": {
            "task": "openwisp_utils.metric_collection.tasks.send_usage_metrics",
            "schedule": timedelta(days=1),
        },
    }

notification_schedule = {
    "notification-delete-tasks": {
        "task": "openwisp_notifications.tasks.delete_old_notifications",
        "schedule": crontab(minute=00, hour=23),
        "args": (90,),
    },
}

if not os.environ.get("USE_OPENWISP_CELERY_TASK_ROUTES_DEFAULTS", True):
    task_routes = {}

app = Celery(
    "openwisp",
    include=["openwisp.tasks"],
    task_routes=task_routes,
    beat_schedule={
        **radius_schedule,
        **users_schedule,
        **topology_schedule,
        **notification_schedule,
        **monitoring_schedule,
        **metric_collection_schedule,
        **firmware_schedule,
    },
)
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
