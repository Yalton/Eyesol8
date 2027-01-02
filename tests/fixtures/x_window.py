"""X11 test app: map a black window after a delay, then maybe paint it red.

Usage: x_window.py MAP_DELAY [PAINT_DELAY]   (seconds; no PAINT_DELAY, no paint)
"""

import sys
import time

from Xlib import X, display

delays = [float(arg) for arg in sys.argv[1:]]
d = display.Display()
screen = d.screen()
window = screen.root.create_window(
    0, 0, screen.width_in_pixels, screen.height_in_pixels, 0, screen.root_depth,
    background_pixel=screen.black_pixel,
)  # fmt: skip
time.sleep(delays[0])
window.map()
d.sync()
print("MAPPED", flush=True)
if len(delays) > 1:
    time.sleep(delays[1])
    gc = window.create_gc(foreground=0xFF0000)
    window.fill_rectangle(gc, 0, 0, screen.width_in_pixels, screen.height_in_pixels)
    d.sync()
    print("PAINTED", flush=True)
while True:
    d.next_event()
