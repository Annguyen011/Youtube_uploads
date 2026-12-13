import os
import unittest
from unittest.mock import patch

import app as app_module


class DisconnectRouteTest(unittest.TestCase):
    def setUp(self):
        self.client = app_module.app.test_client()

    @patch("app.threading.Timer")
    def test_disconnect_schedules_server_stop(self, timer_cls):
        timer = timer_cls.return_value

        response = self.client.post("/disconnect")

        self.assertEqual(response.status_code, 200)
        timer_cls.assert_called_once()
        timer.start.assert_called_once_with()
        timer.daemon = True

    def test_disconnect_rejects_get_requests(self):
        response = self.client.get("/disconnect")

        self.assertEqual(response.status_code, 405)

    def test_homepage_renders_when_disconnect_route_is_missing(self):
        disconnect_view = app_module.app.view_functions.pop("disconnect")
        try:
            response = self.client.get("/")
        finally:
            app_module.app.view_functions["disconnect"] = disconnect_view

        self.assertEqual(response.status_code, 200)
        self.assertNotIn('action="/disconnect"', response.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
