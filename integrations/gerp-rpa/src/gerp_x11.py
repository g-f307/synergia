"""Captura e entrada na janela do Oracle Forms no Linux."""

from io import BytesIO
import os
from pathlib import Path
import shutil
import subprocess
import time

from PIL import Image
from Xlib import X, XK, display, error, protocol
from Xlib.ext import xtest


class GerpError(RuntimeError):
    pass


class FormsConnection(display.Display):
    def list_extensions(self):
        # Only XTEST is used. python-xlib 0.33 can fail while registering
        # unrelated extension notifications on newer XWayland servers.
        return [name for name in super().list_extensions() if name == "XTEST"]


class GerpDisplay:
    def __init__(self):
        # The local XWayland socket can authorize the desktop user without a cookie file.
        if os.environ.get("WAYLAND_DISPLAY") and not Path.home().joinpath(".Xauthority").exists():
            os.environ.setdefault("XAUTHORITY", os.devnull)
        try:
            self.connection = FormsConnection()
        except (error.DisplayError, error.XauthError) as exc:
            raise GerpError("Não foi possível acessar o X11 da sessão gráfica local.") from exc
        self.root = self.connection.screen().root
        self.active_atom = self.connection.intern_atom("_NET_ACTIVE_WINDOW")
        self.windows_atom = self.connection.intern_atom("_NET_CLIENT_LIST")
        self.title_atom = self.connection.intern_atom("_NET_WM_NAME")
        if not self.connection.has_extension("XTEST"):
            raise GerpError("A sessão gráfica não oferece XTEST para interagir com o Oracle Forms.")

    def windows_by_title(self, expected_title):
        items = self.root.get_full_property(self.windows_atom, X.AnyPropertyType)
        if items is None:
            return set()
        windows = set()
        for window_id in items.value:
            window = self.connection.create_resource_object("window", int(window_id))
            try:
                property = window.get_full_property(self.title_atom, X.AnyPropertyType)
                title = property.value if property else window.get_wm_name()
                if isinstance(title, bytes):
                    title = title.decode("utf-8", errors="replace")
                if isinstance(title, str) and title.strip() == expected_title and any(
                    name.startswith("sun-awt-X11") for name in (window.get_wm_class() or ())
                ):
                    windows.add(int(window_id))
            except error.BadWindow:
                continue
        return windows

    def windows(self):
        return self.windows_by_title("GERP Production")

    def open_window(self, window_id):
        return GerpWindow(self, self.connection.create_resource_object("window", window_id))


class GerpWindow:
    def __init__(self, desktop, window):
        self.desktop = desktop
        self.window = window
        self.connection = desktop.connection

    def activate(self):
        if self.active():
            return
        event = protocol.event.ClientMessage(
            window=self.window, client_type=self.desktop.active_atom, data=(32, [2, X.CurrentTime, 0, 0, 0]),
        )
        self.desktop.root.send_event(event, event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask)
        self.connection.flush()
        deadline = time.monotonic() + 20
        while not self.active() and time.monotonic() < deadline:
            time.sleep(0.1)
        if not self.active():
            raise GerpError("O Oracle Forms não recebeu o foco na sessão de coleta.")

    def active(self):
        prop = self.desktop.root.get_full_property(self.desktop.active_atom, X.AnyPropertyType)
        if prop is None or not len(prop.value):
            return False
        window_id = int(prop.value[0])
        seen = set()
        try:
            while window_id and window_id not in seen:
                if window_id == self.window.id:
                    return True
                seen.add(window_id)
                window = self.connection.create_resource_object("window", window_id)
                owner = window.get_wm_transient_for()
                window_id = owner.id if owner else 0
        except error.BadWindow:
            pass
        return False

    def require_active(self):
        if not self.active():
            self.activate()

    def maximize(self):
        atom = self.connection.intern_atom
        event = protocol.event.ClientMessage(
            window=self.window,
            client_type=atom("_NET_WM_STATE"),
            data=(32, [1, atom("_NET_WM_STATE_MAXIMIZED_VERT"), atom("_NET_WM_STATE_MAXIMIZED_HORZ"), 2, 0]),
        )
        self.desktop.root.send_event(event, event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask)
        self.connection.sync()

    def image(self):
        capture = ["magick", "import"] if shutil.which("magick") else ["import"]
        data = subprocess.run(
            [*capture, "-window", hex(self.window.id), "png:-"],
            check=True, capture_output=True, timeout=5,
        ).stdout
        with Image.open(BytesIO(data)) as image:
            return image.convert("RGB")

    def click(self, point):
        self.require_active()
        x, y = point
        geometry = self.window.get_geometry()
        if not (0 <= x < geometry.width and 0 <= y < geometry.height):
            raise GerpError("O controle reconhecido ficou fora dos limites da janela Java.")
        origin = self.desktop.root.translate_coords(self.window, 0, 0)
        xtest.fake_input(self.connection, X.MotionNotify, x=origin.x + x, y=origin.y + y)
        xtest.fake_input(self.connection, X.ButtonPress, 1)
        xtest.fake_input(self.connection, X.ButtonRelease, 1)
        self.connection.sync()

    def key(self, key, *modifiers):
        self.require_active()
        codes = [self.connection.keysym_to_keycode(XK.string_to_keysym(name)) for name in (*modifiers, key)]
        if not all(codes):
            raise GerpError(f"Atalho indisponível na sessão gráfica: {'+'.join((*modifiers, key))}.")
        for code in codes:
            xtest.fake_input(self.connection, X.KeyPress, code)
        for code in reversed(codes):
            xtest.fake_input(self.connection, X.KeyRelease, code)
        self.connection.sync()

    def write(self, text):
        for char in text:
            if char in "%)":
                self.key({"%": "5", ")": "0"}[char], "Shift_L")
            elif char in " -/":
                self.key({" ": "space", "-": "minus", "/": "slash"}[char])
            else:
                self.key(char.lower(), *("Shift_L",) if char.isupper() else ())
