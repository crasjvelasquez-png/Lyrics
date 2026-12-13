import unittest
from unittest import mock

import launch_app


class _ClosedEvent:
    def __init__(self):
        self.callback = None

    def __iadd__(self, callback):
        self.callback = callback
        return self


class _Window:
    def __init__(self):
        self.events = type("Events", (), {"closed": _ClosedEvent()})()
        self.focused = 0

    def bring_to_front(self):
        self.focused += 1


class _Settings(dict):
    def __init__(self, events):
        super().__init__()
        self.events = events

    def __setitem__(self, key, value):
        self.events.append(("setting", key, value))
        super().__setitem__(key, value)


class DesktopBridgeTests(unittest.TestCase):
    def test_manual_window_is_reused_and_session_is_cleaned_when_closed(self):
        window = _Window()
        bridge = launch_app.DesktopBridge()
        with mock.patch("launch_app.webview.create_window", return_value=window) as create_window, mock.patch(
            "launch_app.web_app.MANUAL_TIMING_SESSIONS.delete"
        ) as cleanup:
            self.assertTrue(bridge.open_manual_timing("http://127.0.0.1/timing", "session-id"))
            self.assertFalse(bridge.open_manual_timing("http://127.0.0.1/other", "new-session"))
            create_window.assert_called_once()
            self.assertEqual(window.focused, 1)
            window.events.closed.callback()
            cleanup.assert_called_once_with("session-id")
            self.assertFalse(bridge.manual_timing_open())


class LauncherTests(unittest.TestCase):
    def test_enables_downloads_before_creating_windows(self):
        events = []
        settings = _Settings(events)
        server = mock.Mock()

        def create_window(*args, **kwargs):
            events.append(("window", args[0]))
            return _Window()

        with mock.patch.object(launch_app.webview, "settings", settings), mock.patch(
            "launch_app.find_port", return_value=7431
        ), mock.patch("launch_app.web_app.create_server", return_value=server), mock.patch(
            "launch_app.webview.create_window", side_effect=create_window
        ), mock.patch("launch_app.webview.start"), mock.patch(
            "launch_app.web_app.MANUAL_TIMING_SESSIONS.clear"
        ):
            self.assertEqual(launch_app.main(), 0)

        self.assertEqual(events[0], ("setting", "ALLOW_DOWNLOADS", True))
        self.assertEqual(events[1], ("window", "Lyric Studio"))


if __name__ == "__main__":
    unittest.main()
