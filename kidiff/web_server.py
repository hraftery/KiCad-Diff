import socketserver
import sys

import settings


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
