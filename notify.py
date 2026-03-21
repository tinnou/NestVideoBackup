import os
import smtplib
import traceback
import threading
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from tools import logger

BASE_DIRECTORY = "/videos"

# Thread-safe volume state tracking
_volume_state = {"was_ok": True, "lock": threading.Lock()}


def _get_email_config():
    return {
        "to": os.environ.get("NOTIFY_EMAIL_TO"),
        "from": os.environ.get("NOTIFY_EMAIL_FROM"),
        "smtp_host": os.environ.get("NOTIFY_SMTP_HOST"),
        "smtp_port": int(os.environ.get("NOTIFY_SMTP_PORT", 587)),
        "smtp_user": os.environ.get("NOTIFY_SMTP_USER"),
        "smtp_password": os.environ.get("NOTIFY_SMTP_PASSWORD"),
    }


def notifications_enabled() -> bool:
    config = _get_email_config()
    return all([
        config["to"],
        config["from"],
        config["smtp_host"],
        config["smtp_user"],
        config["smtp_password"],
    ])


def send_error_notification(subject: str, error: Exception, context: str = ""):
    """Send an email notification when an error occurs."""
    if not notifications_enabled():
        logger.debug("Email notifications not configured, skipping.")
        return

    body_lines = [
        "An error occurred in NestVideoBackup.",
        "",
    ]
    if context:
        body_lines += [f"Context: {context}", ""]

    body_lines += [
        f"Error type: {type(error).__name__}",
        f"Error message: {str(error)}",
        "",
        "Traceback:",
        traceback.format_exc(),
    ]

    _send_email(subject, "\n".join(body_lines))


def send_simple_notification(subject: str, body: str):
    """Send a plain email notification without an associated exception."""
    if not notifications_enabled():
        logger.debug("Email notifications not configured, skipping.")
        return

    _send_email(subject, body)


def _send_email(subject: str, body: str):
    config = _get_email_config()

    msg = MIMEMultipart()
    msg["From"] = config["from"]
    msg["To"] = config["to"]
    msg["Subject"] = f"[NestVideoBackup] {subject}"
    msg.attach(MIMEText(body, "plain"))

    try:
        with smtplib.SMTP(config["smtp_host"], config["smtp_port"]) as server:
            server.starttls()
            server.login(config["smtp_user"], config["smtp_password"])
            server.sendmail(config["from"], config["to"], msg.as_string())
        logger.info(f"Notification sent to {config['to']}")
    except Exception as e:
        logger.error(f"Failed to send notification email: {e}")


def _is_volume_accessible() -> bool:
    """Check if the /videos volume is accessible inside the container."""
    try:
        os.stat(BASE_DIRECTORY)
        os.listdir(BASE_DIRECTORY)
        return True
    except OSError:
        return False


def check_volume_health() -> bool:
    """
    Check if the /videos volume is accessible.
    - If it goes down: send one alert email with recovery instructions
    - While still down: log a warning, no repeated emails
    - If it comes back: send a recovery email
    """
    is_ok = _is_volume_accessible()

    with _volume_state["lock"]:
        was_ok = _volume_state["was_ok"]

        if not is_ok and was_ok:
            # Volume just went down — send one alert
            logger.error(f"Volume {BASE_DIRECTORY} is not accessible!")
            _volume_state["was_ok"] = False
            send_simple_notification(
                subject="Volume unreachable — action required",
                body=(
                    f"The video storage volume at {BASE_DIRECTORY} is no longer accessible.\n\n"
                    "Video backups are paused.\n\n"
                    "To restore backups:\n"
                    "  1. Remount the drive on your Mac (e.g. via Disk Utility)\n"
                    "  2. Run: docker compose restart nest_video_backup\n\n"
                    "You will receive another email confirming backups have resumed."
                )
            )

        elif not is_ok and not was_ok:
            # Still down — log only, no repeated emails
            logger.warning(f"Volume {BASE_DIRECTORY} is still not accessible.")

        elif is_ok and not was_ok:
            # Volume came back (e.g. after a manual docker compose restart)
            logger.info(f"Volume {BASE_DIRECTORY} is accessible again.")
            _volume_state["was_ok"] = True
            send_simple_notification(
                subject="Volume reconnected — backups resumed",
                body=(
                    f"The video storage volume at {BASE_DIRECTORY} is accessible again.\n\n"
                    "Video backups have resumed normally."
                )
            )

        elif is_ok:
            logger.debug(f"Volume {BASE_DIRECTORY} is healthy.")

    return is_ok