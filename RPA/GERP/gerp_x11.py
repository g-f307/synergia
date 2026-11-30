"""Captura e entrada na janela do Oracle Forms no Linux."""

from io import BytesIO
import os
from pathlib import Path
import subprocess
import time

from PIL import Image
from Xlib import X, XK, display, error, protocol
from Xlib.ext import xtest


class GerpError(RuntimeError):
    pass


class GerpDisplay:
    def __init__(self):
        # The local XWayland socket can authorize the desktop user without a cookie file.
        if os.environ.get("WAYLAND_DISPLAY") and not Path.home().joinpath(".Xauthority").exists():
            os.environ.setdefault("XAUTHORITY", os.devnull)
        try:
            self.connection = display.Display()
        except (error.DisplayError, error.XauthError) as exc:
            raise GerpError("Não foi possível acessar o X11 da sessão gráfica local.") from exc
        self.root = self.connection.screen().root
        self.active_atom = self.connection.intern_atom("_NET_ACTIVE_WINDOW")
        self.windows_atom = self.connection.intern_atom("_NET_CLIENT_LIST")
        self.title_atom = self.connection.intern_atom("_NET_WM_NAME")
        if not self.connection.has_extension("XTEST"):
            raise GerpError("A sessão gráfica não oferece XTEST para interagir com o Oracle Forms.")

    def windows(self):
        items = self.root.get_full_property(self.windows_atom, X.AnyPropertyType)
        if items is None:
            return set()
        windows = set()
        for window_id in items.value:
            window = self.connection.create_resource_object("window", int(window_id))
            try:
                title = window.get_full_property(self.title_atom, X.AnyPropertyType)
                if title and title.value == "GERP Production" and any(
                    name.startswith("sun-awt-X11") for name in (window.get_wm_class() or ())
                ):
                    windows.add(int(window_id))
            except error.BadWindow:
                continue
        return windows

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
        self.require_active()

    def active(self):
        prop = self.desktop.root.get_full_property(self.desktop.active_atom, X.AnyPropertyType)
        return prop is not None and len(prop.value) > 0 and prop.value[0] == self.window.id

    def require_active(self):
        if not self.active():
            raise GerpError("A janela GERP Production perdeu o foco. Confira a janela e eventuais avisos.")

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
        data = subprocess.run(
            ["magick", "import", "-window", hex(self.window.id), "png:-"],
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
