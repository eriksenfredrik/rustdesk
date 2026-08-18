#!/usr/bin/env python3
from __future__ import annotations

PATTERN_COLORS = (
    (255, 0, 0),
    (0, 255, 0),
    (0, 0, 255),
    (255, 255, 0),
    (255, 0, 255),
    (0, 255, 255),
    (255, 128, 0),
    (128, 0, 255),
    (0, 128, 255),
)


def main() -> None:
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    class Pattern(Gtk.Application):
        def __init__(self) -> None:
            super().__init__(application_id="org.rustdesk.e2e.Pattern")

        def do_activate(self) -> None:
            window = Gtk.ApplicationWindow(application=self)
            window.set_decorated(False)
            window.fullscreen()
            drawing = Gtk.DrawingArea()
            drawing.set_draw_func(self.draw)
            window.set_child(drawing)
            window.present()

        @staticmethod
        def draw(_area, context, width: int, height: int, *_user_data) -> None:
            for index, color in enumerate(PATTERN_COLORS):
                row, column = divmod(index, 3)
                context.set_source_rgb(*(channel / 255 for channel in color))
                context.rectangle(
                    column * width / 3,
                    row * height / 3,
                    width / 3 + 1,
                    height / 3 + 1,
                )
                context.fill()

    Pattern().run(None)


if __name__ == "__main__":
    main()
