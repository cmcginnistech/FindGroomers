from moego_leads.browser import chromium_launch_args
from moego_leads.capture import capture_block_reason


def test_local_capture_without_a_password_is_allowed():
    assert capture_block_reason("", "", on_cloud=False) is None


def test_wrong_password_is_blocked():
    reason = capture_block_reason("nope", "secret", on_cloud=False)
    assert reason is not None


def test_matching_password_is_allowed():
    assert capture_block_reason("secret", "secret", on_cloud=True) is None


def test_public_app_without_a_password_is_blocked():
    reason = capture_block_reason("", "", on_cloud=True)
    assert reason is not None
    assert "CAPTURE_PASSWORD" in reason


def test_container_launch_args_include_shared_memory_flag():
    assert "--disable-dev-shm-usage" in chromium_launch_args()
