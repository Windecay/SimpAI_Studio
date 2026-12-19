"""Shared H3 outpaint geometry and sampling windows for Studio and ComfyD.

MIT License
Copyright (c) 2026

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

import math


def _geometry(width, height, percentages):
    if not any(percentages) or not all(0 <= p <= 200 for p in percentages):
        raise ValueError("Choose at least one video edge to expand (1-200%).")
    # The output keeps the original raster. Only the internal canvas is
    # quantized, so a disabled edge stays at zero even on non-grid sources.
    bands = tuple(max(2, 2 * round(size * p / 200)) if p else 0
                  for size, p in zip((height, height, width, width), percentages))
    top, bottom, left, right = bands
    scale = min(1.0, math.sqrt(1_000_000 / ((width + left + right) * (height + top + bottom))))
    grid = lambda n: max(32, round(n * scale / 32) * 32) if n else 0
    model_bands = tuple(map(grid, bands))
    w, h = grid(width), grid(height)
    if min(w, h) < 96:
        raise ValueError("The H3 source rectangle must be at least 96 pixels on each axis.")
    return bands, model_bands, w, h


def _windows(count, width, height):
    # H3 temporal_shape rounds up to the next 17k + 5 frames.
    total = max(5, count)
    total += (5 - total) % 17
    size = min(total, max(n for n in (56, 73, 90, 107) if n * width * height <= 90_000_000))
    # H3 resets its 1,4,4,4,4 VAE phase every 17 frames.
    last = total - size
    for start in [*range(0, last, 34), last]:
        yield start, size
