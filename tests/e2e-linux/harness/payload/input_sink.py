#!/usr/bin/env python3
from __future__ import annotations

from pathlib import Path

LOG_PATH = Path("/tmp/e2e-events.log")


def main() -> None:
    import gi

    gi.require_version("Gdk", "4.0")
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gdk, Gtk

    LOG_PATH.write_text("", encoding="utf-8")

    class InputSink(Gtk.Application):
        def __init__(self) -> None:
            super().__init__(application_id="org.rustdesk.e2e.InputSink")
            self.label = Gtk.Label()

        def record(self, line: str) -> None:
            with LOG_PATH.open("a", encoding="utf-8") as output:
                output.write(f"{line}\n")
            self.label.set_text(line)

        def do_activate(self) -> None:
            window = Gtk.ApplicationWindow(application=self)
            window.set_decorated(False)
            window.fullscreen()
            self.label.set_markup('<span foreground="white" size="50000">READY</span>')
            window.set_child(self.label)

            keys = Gtk.EventControllerKey()
            keys.connect("key-pressed", self.on_key)
            window.add_controller(keys)
            clicks = Gtk.GestureClick()
            clicks.connect("pressed", self.on_click)
            window.add_controller(clicks)
            window.present()

        def on_key(self, _controller, keyval, _keycode, _state) -> bool:
            name = Gdk.keyval_name(keyval) or str(keyval)
            self.record(f"KEY {name}")
            character = chr(Gdk.keyval_to_unicode(keyval)) if Gdk.keyval_to_unicode(keyval) else ""
            if character.isprintable():
                self.record(f"TEXT {character}")
            return False

        def on_click(self, _gesture, _count, x: float, y: float) -> None:
            self.record(f"CLICK {int(x)} {int(y)}")

    InputSink().run(None)


if __name__ == "__main__":
    main()
