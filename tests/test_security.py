import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core.errors import ForbiddenError, ValidationError  # noqa: E402
from app.security import assert_access, get_user, require_write  # noqa: E402


class SecurityTests(unittest.TestCase):
    def test_missing_token_rejected(self):
        with self.assertRaises(ValidationError):
            get_user({})

    def test_viewer_cannot_write(self):
        user = get_user({"X-API-Key": "viewer-token"})
        with self.assertRaises(ForbiddenError):
            require_write(user)

    def test_batch_owner_isolation(self):
        teacher = get_user({"X-API-Key": "teacher-token"})
        admin = get_user({"X-API-Key": "admin-token"})
        batch = {"owner": "其他教师"}
        with self.assertRaises(ForbiddenError):
            assert_access(teacher, batch)
        assert_access(admin, batch)


if __name__ == "__main__":
    unittest.main()
