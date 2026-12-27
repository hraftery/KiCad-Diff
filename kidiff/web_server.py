import socketserver
import sys
import threading
import time

import settings


SHUTDOWN_PATH = "/shutdown"
HEARTBEAT_PATH = "/heartbeat"
SHUTDOWN_HEADER = "X-Kidiff-Shutdown"


class KidiffHTTPServer(socketserver.TCPServer):
    def handle_error(self, request, client_address):
        # Browsers occasionally cancel an initial request before the
        # response headers are written, raising BrokenPipeError or
        # ConnectionResetError here. That is not a server failure, so keep
        # it quiet unless verbose mode asked for the raw detail.
        _, error, _ = sys.exc_info()
        if settings.verbose == 0 and isinstance(
            error, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)
        ):
            return
        super().handle_error(request, client_address)


class ActivityTracker:
    """Track the last time the served pages were active.

    An optional idle timeout lets detached/plugin launches exit after the
    browser tab is closed instead of lingering forever. The served pages send
    a periodic heartbeat while open; an idle timeout of zero disables it.
    """

    def __init__(self, timeout=0.0, clock=None):
        self.timeout = max(0.0, float(timeout or 0.0))
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._last = self._clock()

    def touch(self):
        with self._lock:
            self._last = self._clock()

    def idle_for(self):
        with self._lock:
            return self._clock() - self._last

    def expired(self):
        return self.timeout > 0 and self.idle_for() >= self.timeout


def start_idle_watchdog(server, tracker, poll_interval=None):
    """Start a daemon thread that shuts ``server`` down after idle timeout.

    Returns a ``threading.Event`` that stops the watchdog, or ``None`` when
    idle shutdown is disabled.
    """

    if tracker.timeout <= 0:
        return None

    if poll_interval is None:
        poll_interval = min(1.0, max(0.05, tracker.timeout / 4.0))

    stop_event = threading.Event()

    def watch():
        while not stop_event.wait(poll_interval):
            if tracker.expired():
                server.shutdown()
                return

    thread = threading.Thread(
        target=watch, name="kidiff-idle-watchdog", daemon=True
    )
    thread.start()
    return stop_event


def trigger_server_shutdown(server):
    """Ask ``server`` to leave ``serve_forever`` from a separate thread.

    ``shutdown()`` must not be called from the server thread itself: it waits
    for ``serve_forever`` to notice the flag and return, which would deadlock.
    """

    thread = threading.Thread(
        target=server.shutdown, name="kidiff-shutdown", daemon=True
    )
    thread.start()
    return thread


def is_shutdown_request(path, headers, client_address=None):
    """Whether a POST is a valid shutdown request.

    The custom header is a simple sanity check.
    """
    
    path_only = path.split("?", 1)[0]
    if path_only != SHUTDOWN_PATH:
        return False
    return headers.get(SHUTDOWN_HEADER) == "1"
