// Client side of the KiCad-Diff webserver lifecycle:
// - a "Stop server" button (shown only when served over HTTP/HTTPS), and
// - a heartbeat that keeps a detached plugin launch alive while the page is
//   open. When the browser tab closes the heartbeat stops and the server exits
//   after its idle timeout.

(function () {
    var HEARTBEAT_INTERVAL_MS = 2200;

    function is_served_page() {
        return (
            window.location.protocol === "http:" ||
            window.location.protocol === "https:"
        );
    }

    function shutdown_buttons() {
        return document.querySelectorAll("[data-kidiff-shutdown]");
    }

    function request_shutdown() {
        var buttons = shutdown_buttons();
        Array.prototype.forEach.call(buttons, function (button) {
            button.disabled = true;
        });

        fetch("/shutdown", {
            method: "POST",
            headers: {"X-Kidiff-Shutdown": "1"},
            cache: "no-store"
        }).then(function (response) {
            if (!response.ok) {
                throw new Error("shutdown request failed: " + response.status);
            }
            document.body.innerHTML =
                '<p style="padding: 12px;">KiCad-Diff server stopped. ' +
                "You can close this tab.</p>";
        }).catch(function (error) {
            console.error("[kidiff shutdown]", error);
            Array.prototype.forEach.call(buttons, function (button) {
                button.disabled = false;
            });
            var status = document.getElementById("kidiff-shutdown-status");
            if (status) {
                status.textContent = "Could not stop the server.";
            }
        });
    }

    function show_shutdown_controls() {
        Array.prototype.forEach.call(shutdown_buttons(), function (button) {
            button.style.display = "";
            button.addEventListener("click", request_shutdown);
        });
    }

    function send_heartbeat() {
        fetch("/heartbeat", {
            method: "GET",
            cache: "no-store",
            keepalive: true
        }).catch(function () {
            // The server may already be shutting down or unreachable.
        });
    }

    function init() {
        if (!is_served_page()) {
            return;
        }
        show_shutdown_controls();
        send_heartbeat();
        window.setInterval(send_heartbeat, HEARTBEAT_INTERVAL_MS);
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", init);
    } else {
        init();
    }
})();
