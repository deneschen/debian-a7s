/*
 * a7s-boot-splash - small dependency-free framebuffer boot animation.
 *
 * The image has DRM fbdev emulation but no bound framebuffer console, so the
 * panel stays black until a userspace client draws.  This program paints the
 * sunxi-drm /dev/fb0 directly and is intentionally self-contained.
 */
#define _GNU_SOURCE

#include <errno.h>
#include <fcntl.h>
#include <glob.h>
#include <linux/fb.h>
#include <limits.h>
#include <math.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#include "a7s-drm-uapi.h"

#ifndef FBIOGET_VSCREENINFO
#define FBIOGET_VSCREENINFO 0x4600
#define FBIOGET_FSCREENINFO 0x4602
#endif

#define PI_D 3.14159265358979323846
#define DEG (PI_D / 180.0)

typedef struct {
	uint8_t *pixels;
	int w;
	int h;
	int stride;
	struct fb_bitfield red;
	struct fb_bitfield green;
	struct fb_bitfield blue;
} canvas_t;

typedef struct {
	int fd;
	canvas_t fb;
	canvas_t bg;
	size_t map_len;
	struct fb_var_screeninfo var;
	struct fb_fix_screeninfo fix;
} framebuffer_t;

typedef struct {
	char ch;
	uint8_t row[7];
} glyph_t;

typedef struct {
	char ch;
	uint8_t row[9];
} big_glyph_t;

static volatile sig_atomic_t stop_requested;

static const glyph_t glyphs[] = {
	{' ', {0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00}},
	{'-', {0x00, 0x00, 0x00, 0x1f, 0x00, 0x00, 0x00}},
	{'.', {0x00, 0x00, 0x00, 0x00, 0x00, 0x06, 0x06}},
	{'/', {0x01, 0x02, 0x02, 0x04, 0x08, 0x08, 0x10}},
	{'%', {0x19, 0x1b, 0x02, 0x04, 0x08, 0x1b, 0x13}},
	{':', {0x00, 0x06, 0x06, 0x00, 0x06, 0x06, 0x00}},
	{'0', {0x0e, 0x11, 0x13, 0x15, 0x19, 0x11, 0x0e}},
	{'1', {0x04, 0x0c, 0x04, 0x04, 0x04, 0x04, 0x0e}},
	{'2', {0x0e, 0x11, 0x01, 0x02, 0x04, 0x08, 0x1f}},
	{'3', {0x1e, 0x01, 0x01, 0x0e, 0x01, 0x01, 0x1e}},
	{'4', {0x02, 0x06, 0x0a, 0x12, 0x1f, 0x02, 0x02}},
	{'5', {0x1f, 0x10, 0x10, 0x1e, 0x01, 0x01, 0x1e}},
	{'6', {0x0e, 0x10, 0x10, 0x1e, 0x11, 0x11, 0x0e}},
	{'7', {0x1f, 0x01, 0x02, 0x04, 0x08, 0x08, 0x08}},
	{'8', {0x0e, 0x11, 0x11, 0x0e, 0x11, 0x11, 0x0e}},
	{'9', {0x0e, 0x11, 0x11, 0x0f, 0x01, 0x01, 0x0e}},
	{'A', {0x0e, 0x11, 0x11, 0x1f, 0x11, 0x11, 0x11}},
	{'B', {0x1e, 0x11, 0x11, 0x1e, 0x11, 0x11, 0x1e}},
	{'C', {0x0e, 0x11, 0x10, 0x10, 0x10, 0x11, 0x0e}},
	{'D', {0x1e, 0x11, 0x11, 0x11, 0x11, 0x11, 0x1e}},
	{'E', {0x1f, 0x10, 0x10, 0x1e, 0x10, 0x10, 0x1f}},
	{'F', {0x1f, 0x10, 0x10, 0x1e, 0x10, 0x10, 0x10}},
	{'G', {0x0e, 0x11, 0x10, 0x17, 0x11, 0x11, 0x0f}},
	{'H', {0x11, 0x11, 0x11, 0x1f, 0x11, 0x11, 0x11}},
	{'I', {0x1f, 0x04, 0x04, 0x04, 0x04, 0x04, 0x1f}},
	{'J', {0x07, 0x02, 0x02, 0x02, 0x02, 0x12, 0x0c}},
	{'K', {0x11, 0x12, 0x14, 0x18, 0x14, 0x12, 0x11}},
	{'L', {0x10, 0x10, 0x10, 0x10, 0x10, 0x10, 0x1f}},
	{'M', {0x11, 0x1b, 0x15, 0x15, 0x11, 0x11, 0x11}},
	{'N', {0x11, 0x19, 0x15, 0x13, 0x11, 0x11, 0x11}},
	{'O', {0x0e, 0x11, 0x11, 0x11, 0x11, 0x11, 0x0e}},
	{'P', {0x1e, 0x11, 0x11, 0x1e, 0x10, 0x10, 0x10}},
	{'Q', {0x0e, 0x11, 0x11, 0x11, 0x15, 0x12, 0x0d}},
	{'R', {0x1e, 0x11, 0x11, 0x1e, 0x14, 0x12, 0x11}},
	{'S', {0x0e, 0x11, 0x10, 0x0e, 0x01, 0x11, 0x0e}},
	{'T', {0x1f, 0x04, 0x04, 0x04, 0x04, 0x04, 0x04}},
	{'U', {0x11, 0x11, 0x11, 0x11, 0x11, 0x11, 0x0e}},
	{'V', {0x11, 0x11, 0x11, 0x11, 0x11, 0x0a, 0x04}},
	{'W', {0x11, 0x11, 0x11, 0x15, 0x15, 0x15, 0x0a}},
	{'X', {0x11, 0x11, 0x0a, 0x04, 0x0a, 0x11, 0x11}},
	{'Y', {0x11, 0x11, 0x0a, 0x04, 0x04, 0x04, 0x04}},
	{'Z', {0x1f, 0x01, 0x02, 0x04, 0x08, 0x10, 0x1f}},
};

static const big_glyph_t big_glyphs[] = {
	{'A', {0x1c, 0x36, 0x63, 0x63, 0x7f, 0x63, 0x63, 0x63, 0x63}},
	{'7', {0x7f, 0x63, 0x06, 0x0c, 0x18, 0x30, 0x30, 0x30, 0x30}},
	{'S', {0x3e, 0x60, 0x60, 0x3c, 0x06, 0x03, 0x03, 0x46, 0x3c}},
};

static const glyph_t *find_glyph(char ch)
{
	size_t i;

	if (ch >= 'a' && ch <= 'z')
		ch = (char)(ch - 'a' + 'A');
	for (i = 0; i < sizeof(glyphs) / sizeof(glyphs[0]); i++) {
		if (glyphs[i].ch == ch)
			return &glyphs[i];
	}
	return &glyphs[0];
}

static inline uint32_t rgb(const canvas_t *c, int r, int g, int b)
{
	if (r < 0)
		r = 0;
	if (g < 0)
		g = 0;
	if (b < 0)
		b = 0;
	if (r > 255)
		r = 255;
	if (g > 255)
		g = 255;
	if (b > 255)
		b = 255;
	return ((uint32_t)r << c->red.offset) |
	       ((uint32_t)g << c->green.offset) |
	       ((uint32_t)b << c->blue.offset);
}

static inline void put_pixel(canvas_t *c, int x, int y, uint32_t value)
{
	if ((unsigned int)x >= (unsigned int)c->w ||
	    (unsigned int)y >= (unsigned int)c->h)
		return;
	*(uint32_t *)(c->pixels + (size_t)y * c->stride + (size_t)x * 4) =
		value;
}

static void fill_rect(canvas_t *c, int x, int y, int w, int h, uint32_t value)
{
	int x0 = x < 0 ? 0 : x;
	int y0 = y < 0 ? 0 : y;
	int x1 = x + w;
	int y1 = y + h;
	int yy;

	if (x1 > c->w)
		x1 = c->w;
	if (y1 > c->h)
		y1 = c->h;
	if (x0 >= x1 || y0 >= y1)
		return;
	for (yy = y0; yy < y1; yy++) {
		uint32_t *row = (uint32_t *)(c->pixels +
					    (size_t)yy * c->stride);
		int xx;
		for (xx = x0; xx < x1; xx++)
			row[xx] = value;
	}
}

static void restore_rect(canvas_t *dst, const canvas_t *bg, int x, int y,
			 int w, int h)
{
	int x0 = x < 0 ? 0 : x;
	int y0 = y < 0 ? 0 : y;
	int x1 = x + w;
	int y1 = y + h;
	int yy;

	if (x1 > dst->w)
		x1 = dst->w;
	if (y1 > dst->h)
		y1 = dst->h;
	if (x0 >= x1 || y0 >= y1)
		return;
	for (yy = y0; yy < y1; yy++)
		memcpy(dst->pixels + (size_t)yy * dst->stride + (size_t)x0 * 4,
		       bg->pixels + (size_t)yy * bg->stride + (size_t)x0 * 4,
		       (size_t)(x1 - x0) * 4);
}

static inline int channel(uint32_t value, const struct fb_bitfield *field)
{
	uint32_t mask = (1u << field->length) - 1u;
	return (int)((value >> field->offset) & mask);
}

static uint32_t blend(const canvas_t *c, uint32_t dst, uint32_t src, int alpha)
{
	int dr = channel(dst, &c->red);
	int dg = channel(dst, &c->green);
	int db = channel(dst, &c->blue);
	int sr = channel(src, &c->red);
	int sg = channel(src, &c->green);
	int sb = channel(src, &c->blue);

	if (alpha <= 0)
		return dst;
	if (alpha >= 255)
		return src;
	return rgb(c, dr + (sr - dr) * alpha / 255,
		   dg + (sg - dg) * alpha / 255,
		   db + (sb - db) * alpha / 255);
}

static void blend_pixel(canvas_t *c, int x, int y, uint32_t src, int alpha)
{
	uint32_t *p;

	if ((unsigned int)x >= (unsigned int)c->w ||
	    (unsigned int)y >= (unsigned int)c->h || alpha <= 0)
		return;
	p = (uint32_t *)(c->pixels + (size_t)y * c->stride + (size_t)x * 4);
	*p = blend(c, *p, src, alpha);
}

static void draw_disc(canvas_t *c, int cx, int cy, int radius, uint32_t color,
		      int alpha)
{
	int y;

	for (y = -radius; y <= radius; y++) {
		int x;
		for (x = -radius; x <= radius; x++) {
			int d2 = x * x + y * y;
			int edge;
			int a;

			if (d2 > radius * radius)
				continue;
			edge = radius * radius - d2;
			a = alpha;
			if (edge < radius * 2)
				a = alpha * edge / (radius * 2);
			blend_pixel(c, cx + x, cy + y, color, a);
		}
	}
}

static void draw_ring(canvas_t *c, int cx, int cy, double radius,
		      double thickness, double start_angle, double arc_length,
		      uint32_t color, int alpha, int track_alpha)
{
	int r_outer = (int)(radius + thickness + 4.0);
	int y;

	for (y = -r_outer; y <= r_outer; y++) {
		int x;
		for (x = -r_outer; x <= r_outer; x++) {
			double d2 = (double)x * x + (double)y * y;
			double d;
			double edge;
			int a;
			double angle;
			double rel;

			if (d2 > (double)(r_outer * r_outer) ||
			    d2 < (double)((int)(radius - thickness - 4.0) *
					  (int)(radius - thickness - 4.0)))
				continue;
			d = sqrt(d2);
			edge = fabs(d - radius);
			if (edge > thickness + 1.0)
				continue;
			a = track_alpha;
			if (edge <= thickness) {
				angle = atan2((double)y, (double)x);
				if (angle < 0)
					angle += 2.0 * PI_D;
				rel = fmod(angle - start_angle, 2.0 * PI_D);
				if (rel < 0)
					rel += 2.0 * PI_D;
				if (rel <= arc_length) {
					double fade = 1.0 - rel / arc_length;
					a = alpha * (45 + (int)(210.0 * fade)) /
					    255;
				}
			}
			if (edge > thickness)
				a = a * (int)((thickness + 1.0 - edge) * 255.0) /
				    255;
			if (a > 0)
				blend_pixel(c, cx + x, cy + y, color, a);
		}
	}
}

static int text_width(const char *text, int scale, int spacing)
{
	int n = (int)strlen(text);

	if (n <= 0)
		return 0;
	return n * 5 * scale + (n - 1) * spacing;
}

static void draw_text(canvas_t *c, int x, int y, const char *text, int scale,
		      int spacing, uint32_t color)
{
	const unsigned char *p;

	for (p = (const unsigned char *)text; *p; p++) {
		const glyph_t *g = find_glyph((char)*p);
		int row;

		for (row = 0; row < 7; row++) {
			int col;
			for (col = 0; col < 5; col++) {
				if (g->row[row] & (1u << (4 - col)))
					fill_rect(c, x + col * scale,
						  y + row * scale, scale,
						  scale, color);
			}
		}
		x += 5 * scale + spacing;
	}
}

static void draw_text_center(canvas_t *c, int y, const char *text, int scale,
			     int spacing, uint32_t color)
{
	int width = text_width(text, scale, spacing);

	draw_text(c, (c->w - width) / 2, y, text, scale, spacing, color);
}

static int big_text_width(int scale, int spacing)
{
	return 3 * 7 * scale + 2 * spacing;
}

static void draw_big_text(canvas_t *c, int x, int y, int scale, int spacing,
			  uint32_t color)
{
	size_t i;

	for (i = 0; i < sizeof(big_glyphs) / sizeof(big_glyphs[0]); i++) {
		const big_glyph_t *g = &big_glyphs[i];
		int row;

		for (row = 0; row < 9; row++) {
			int col;
			for (col = 0; col < 7; col++) {
				if (g->row[row] & (1u << (6 - col)))
					fill_rect(c, x + col * scale,
						  y + row * scale, scale,
						  scale, color);
			}
		}
		x += 7 * scale + spacing;
	}
}

static void draw_big_text_shadow(canvas_t *c, int x, int y, int scale,
				 int spacing, uint32_t color,
				 uint32_t shadow, int offset)
{
	draw_big_text(c, x + offset, y + offset, scale, spacing, shadow);
	draw_big_text(c, x, y, scale, spacing, color);
}

static uint32_t hash32(uint32_t x)
{
	x ^= x >> 16;
	x *= 0x7feb352dU;
	x ^= x >> 15;
	x *= 0x846ca68bU;
	x ^= x >> 16;
	return x;
}

static void make_background(canvas_t *c)
{
	int y;

	for (y = 0; y < c->h; y++) {
		uint32_t *row = (uint32_t *)(c->pixels + (size_t)y * c->stride);
		double ty = (double)y / (double)(c->h > 1 ? c->h - 1 : 1);
		int x;

		for (x = 0; x < c->w; x++) {
			double dx = ((double)x - c->w * 0.5) /
				    (c->h * 0.56);
			double dy = ((double)y - c->h * 0.42) /
				    (c->h * 0.56);
			double dist = sqrt(dx * dx + dy * dy);
			double glow = 0.0;
			int r = 6 + (int)(ty * 6.0);
			int g = 17 + (int)(ty * 19.0);
			int b = 25 + (int)(ty * 27.0);

			if (dist < 1.0) {
				double q = 1.0 - dist;
				glow = q * q * q;
			}
			r += (int)(glow * 24.0);
			g += (int)(glow * 15.0);
			b += (int)(glow * 8.0);
			if ((x & 63) == 0 || (y & 63) == 0) {
				r += 2;
				g += 3;
				b += 4;
			}
			if ((y % 3) == 0) {
				r -= 1;
				g -= 1;
				b -= 1;
			}
			row[x] = rgb(c, r, g, b);
		}
	}

	for (y = 0; y < 96; y++) {
		uint32_t h = hash32((uint32_t)y * 0x9e3779b9U + 0x51ed270bU);
		int x = (int)(h % (uint32_t)c->w);
		int sy = (int)((h >> 8) % (uint32_t)c->h);
		int bright = 34 + (int)((h >> 16) % 54);
		uint32_t color = rgb(c, bright, bright + 8, bright + 14);
		int radius = ((h >> 24) & 7U) == 0U ? 2 : 1;

		draw_disc(c, x, sy, radius, color, 120);
	}
}

static void draw_corner_marks(canvas_t *c, uint32_t color)
{
	int m = c->h / 18;
	int t = c->h / 180;
	int x0 = c->w / 24;
	int y0 = c->h / 24;

	if (t < 2)
		t = 2;
	fill_rect(c, x0, y0, m, t, color);
	fill_rect(c, x0, y0, t, m, color);
	fill_rect(c, c->w - x0 - m, y0, m, t, color);
	fill_rect(c, c->w - x0 - t, y0, t, m, color);
	fill_rect(c, x0, c->h - y0 - t, m, t, color);
	fill_rect(c, x0, c->h - y0 - m, t, m, color);
	fill_rect(c, c->w - x0 - m, c->h - y0 - t, m, t, color);
	fill_rect(c, c->w - x0 - t, c->h - y0 - m, t, m, color);
}

static void draw_boot_frame(canvas_t *c, const canvas_t *bg, double elapsed,
			    double ready_for)
{
	int cx = c->w / 2;
	int cy = c->h * 42 / 100;
	double radius = c->h * 0.165;
	double thickness = c->h / 180.0;
	double inner = radius * 0.68;
	double inner_thickness = thickness * 0.55;
	double spin = elapsed * 62.0 * DEG;
	double inner_spin = -elapsed * 95.0 * DEG;
	double orbit = -elapsed * 115.0 * DEG;
	int pulse = (int)(sin(elapsed * 2.4) * c->h / 360.0);
	int ring_dirty = (int)(radius * 1.55 + 8.0);
	int bottom_y = c->h * 72 / 100;
	int bottom_h = c->h * 22 / 100;
	bool ready = ready_for >= 0.0;
	uint32_t amber = rgb(c, 255, 142, 62);
	uint32_t cyan = rgb(c, 54, 213, 226);
	uint32_t warm = rgb(c, 250, 244, 232);
	uint32_t muted = rgb(c, 127, 151, 160);
	uint32_t track = rgb(c, 30, 49, 58);
	char progress_text[32];
	double progress;
	int bar_w;
	int bar_x;
	int bar_y;
	int bar_h;
	int fill_w;
	int text_scale = c->h / 216;
	int logo_scale = c->h / 120;
	int sub_scale = c->h / 270;
	int footer_scale = c->h / 360;
	int logo_w;
	int logo_y;
	int ring_color_alpha;

	if (text_scale < 2)
		text_scale = 2;
	if (logo_scale < 3)
		logo_scale = 3;
	if (sub_scale < 2)
		sub_scale = 2;
	if (footer_scale < 1)
		footer_scale = 1;

	restore_rect(c, bg, cx - ring_dirty, cy - ring_dirty,
		     ring_dirty * 2, ring_dirty * 2);
	restore_rect(c, bg, c->w / 8, bottom_y - c->h / 30,
		     c->w * 3 / 4, bottom_h + c->h / 12);

	ring_color_alpha = ready ? 238 : 214;
	draw_ring(c, cx, cy, radius + pulse * 0.35, thickness,
		  spin, ready ? 2.0 * PI_D : 292.0 * DEG, amber,
		  ring_color_alpha, 34);
	draw_ring(c, cx, cy, inner, inner_thickness, inner_spin,
		  ready ? 2.0 * PI_D : 218.0 * DEG, cyan,
		  ready ? 220 : 178, 22);

	/* Orbiting marker. */
	{
		int ox = cx + (int)(cos(orbit) * (radius + c->h * 0.032));
		int oy = cy + (int)(sin(orbit) * (radius + c->h * 0.032));
		draw_disc(c, ox, oy, (int)(c->h / 110.0), track, 180);
		draw_disc(c, ox, oy, (int)(c->h / 145.0), amber, 235);
	}

	/* A7S wordmark. */
	logo_w = big_text_width(logo_scale, logo_scale * 2);
	logo_y = cy - (9 * logo_scale) / 2 - sub_scale * 3;
	draw_big_text_shadow(c, (c->w - logo_w) / 2, logo_y, logo_scale,
			     logo_scale * 2,
			     ready ? warm : rgb(c, 246, 234, 218),
			     rgb(c, 74, 35, 16), 2);
	fill_rect(c, (c->w - logo_w * 3 / 5) / 2,
		  logo_y + 9 * logo_scale + logo_scale * 2,
		  logo_w * 3 / 5, logo_scale / 3 + 2,
		  ready ? cyan : amber);

	draw_text_center(c, logo_y + 9 * logo_scale + sub_scale * 12,
			 ready ? "READY" : "A733", sub_scale,
			 sub_scale * 2, ready ? cyan : muted);

	/* Status and progress. */
	draw_text_center(c, bottom_y, ready ? "SYSTEM READY" : "BOOTING",
			 text_scale, text_scale * 2,
			 ready ? cyan : warm);
	draw_text_center(c, bottom_y + text_scale * 11,
			 "DEBIAN TRIXIE", footer_scale,
			 footer_scale * 2, muted);

	bar_w = c->w * 30 / 100;
	bar_x = (c->w - bar_w) / 2;
	bar_y = c->h * 87 / 100;
	bar_h = c->h / 360;
	if (bar_h < 3)
		bar_h = 3;
	progress = ready ? 1.0 : 1.0 - exp(-elapsed / 3.8);
	if (progress > 0.93 && !ready)
		progress = 0.93;
	fill_w = (int)(bar_w * progress);
	fill_rect(c, bar_x, bar_y, bar_w, bar_h, track);
	fill_rect(c, bar_x, bar_y, fill_w, bar_h,
		  ready ? cyan : amber);
	draw_disc(c, bar_x + fill_w, bar_y + bar_h / 2, bar_h * 2,
		  ready ? cyan : amber, 150);
	snprintf(progress_text, sizeof(progress_text), "%d%%",
		 ready ? 100 : (int)(progress * 100.0));
	draw_text_center(c, bar_y + bar_h + c->h / 72, progress_text,
			 footer_scale, footer_scale * 2, muted);

	draw_corner_marks(c, rgb(c, 47, 74, 82));
}

static void draw_test_frame(canvas_t *c)
{
	static const struct {
		int r;
		int g;
		int b;
	} bars[] = {
		{235, 52, 52}, {235, 158, 52}, {224, 222, 66},
		{54, 196, 104}, {54, 178, 212}, {72, 92, 214},
		{204, 66, 178},
	};
	int border = c->h / 90;
	int bar_y = c->h * 72 / 100;
	int bar_h = c->h * 12 / 100;
	int bar_w = c->w / (int)(sizeof(bars) / sizeof(bars[0]));
	int i;
	int logo_scale = c->h / 90;
	int title_scale = c->h / 150;
	int info_scale = c->h / 240;

	if (border < 4)
		border = 4;
	if (title_scale < 3)
		title_scale = 3;
	if (info_scale < 2)
		info_scale = 2;

	fill_rect(c, 0, 0, c->w, border, rgb(c, 238, 238, 232));
	fill_rect(c, 0, c->h - border, c->w, border, rgb(c, 238, 238, 232));
	fill_rect(c, 0, 0, border, c->h, rgb(c, 238, 238, 232));
	fill_rect(c, c->w - border, 0, border, c->h, rgb(c, 238, 238, 232));
	draw_corner_marks(c, rgb(c, 255, 142, 62));
	draw_big_text(c, (c->w - big_text_width(logo_scale, logo_scale * 2)) / 2,
		      c->h * 18 / 100, logo_scale, logo_scale * 2,
		      rgb(c, 246, 238, 222));
	draw_text_center(c, c->h * 44 / 100, "DISPLAY TEST", title_scale,
			 title_scale * 2, rgb(c, 54, 213, 226));
	draw_text_center(c, c->h * 54 / 100, "1920 X 1080 / 32BPP",
			 info_scale, info_scale * 2, rgb(c, 147, 170, 178));
	draw_text_center(c, c->h * 60 / 100, "DP-1 CONNECTED / FB0 OK",
			 info_scale, info_scale * 2, rgb(c, 147, 170, 178));

	for (i = 0; i < (int)(sizeof(bars) / sizeof(bars[0])); i++)
		fill_rect(c, i * bar_w, bar_y, bar_w, bar_h,
			  rgb(c, bars[i].r, bars[i].g, bars[i].b));
	draw_text_center(c, bar_y + bar_h + c->h / 40,
			 "CHECK CORNERS / COLORS / OVERSCAN", info_scale,
			 info_scale * 2, rgb(c, 147, 170, 178));
}

static void draw_shutdown_frame(canvas_t *c, const canvas_t *bg, double p)
{
	int cx = c->w / 2;
	int cy = c->h * 42 / 100;
	double radius = c->h * 0.165 * (1.0 - p * 0.72);
	double thickness = c->h / 180.0;
	uint32_t amber = rgb(c, 255, 142, 62);
	uint32_t muted = rgb(c, 127, 151, 160);
	int text_scale = c->h / 216;
	int bar_w;
	int bar_x;
	int bar_y;
	int bar_h;
	int fill_w;

	if (text_scale < 3)
		text_scale = 3;
	restore_rect(c, bg, 0, 0, c->w, c->h);
	if (radius > 4.0)
		draw_ring(c, cx, cy, radius, thickness,
			  p * 180.0 * DEG, (1.0 - p) * 280.0 * DEG,
			  amber, 190, 26);
	draw_text_center(c, c->h * 60 / 100, "SHUTTING DOWN",
			 text_scale, text_scale * 2, amber);
	bar_w = c->w * 24 / 100;
	bar_x = (c->w - bar_w) / 2;
	bar_y = c->h * 70 / 100;
	bar_h = c->h / 360;
	if (bar_h < 3)
		bar_h = 3;
	fill_w = (int)(bar_w * (1.0 - p));
	fill_rect(c, bar_x, bar_y, bar_w, bar_h, rgb(c, 30, 49, 58));
	fill_rect(c, (c->w - fill_w) / 2, bar_y, fill_w, bar_h, amber);
	draw_text_center(c, bar_y + c->h / 18, "POWER OFF", c->h / 360,
			 c->h / 180, muted);

	if (p >= 0.98)
		fill_rect(c, 0, 0, c->w, c->h, rgb(c, 0, 0, 0));
}

static int open_framebuffer(framebuffer_t *fb)
{
	struct fb_var_screeninfo var;
	struct fb_fix_screeninfo fix;
	size_t visible;
	size_t map_len;
	long page;
	void *mem;

	memset(fb, 0, sizeof(*fb));
	fb->fd = open("/dev/fb0", O_RDWR | O_CLOEXEC);
	if (fb->fd < 0)
		return -1;
	if (ioctl(fb->fd, FBIOGET_VSCREENINFO, &var) < 0 ||
	    ioctl(fb->fd, FBIOGET_FSCREENINFO, &fix) < 0)
		goto fail;
	if (var.bits_per_pixel != 32 || var.xres == 0 || var.yres == 0)
		goto fail;
	if (fix.line_length < var.xres * 4)
		goto fail;
	if (var.yres_virtual < var.yres)
		var.yres_virtual = var.yres;
	visible = (size_t)fix.line_length * var.yres;
	map_len = (size_t)fix.line_length * var.yres_virtual;
	page = sysconf(_SC_PAGESIZE);
	if (page <= 0)
		goto fail;
	map_len = (map_len + (size_t)page - 1) & ~((size_t)page - 1);
	mem = mmap(NULL, map_len, PROT_READ | PROT_WRITE, MAP_SHARED, fb->fd, 0);
	if (mem == MAP_FAILED)
		goto fail;
	fb->var = var;
	fb->fix = fix;
	fb->map_len = map_len;
	fb->fb.pixels = mem;
	fb->fb.w = (int)var.xres;
	fb->fb.h = (int)var.yres;
	fb->fb.stride = (int)fix.line_length;
	fb->fb.red = var.red;
	fb->fb.green = var.green;
	fb->fb.blue = var.blue;
	fb->bg = fb->fb;
	fb->bg.pixels = calloc(1, visible);
	if (!fb->bg.pixels)
		goto fail_map;
	fb->bg.stride = (int)fix.line_length;
	(void)visible;
	return 0;

fail_map:
	munmap(mem, map_len);
fail:
	close(fb->fd);
	fb->fd = -1;
	return -1;
}

static void close_framebuffer(framebuffer_t *fb)
{
	if (fb->bg.pixels) {
		free(fb->bg.pixels);
		fb->bg.pixels = NULL;
	}
	if (fb->fb.pixels && fb->fb.pixels != MAP_FAILED)
		munmap(fb->fb.pixels, fb->map_len);
	fb->fb.pixels = NULL;
	if (fb->fd >= 0)
		close(fb->fd);
	fb->fd = -1;
}

/*
 * The sunxi fbdev can be recreated when the Type-C/DP link finishes
 * training.  The old mmap then points at a framebuffer that is no longer
 * scanned out, so compare the identity and remap when it changes.
 */
static bool framebuffer_changed(const framebuffer_t *fb)
{
	struct fb_var_screeninfo var;
	struct fb_fix_screeninfo fix;
	int fd;
	int ret;

	fd = open("/dev/fb0", O_RDONLY | O_CLOEXEC);
	if (fd < 0)
		return true;
	ret = ioctl(fd, FBIOGET_VSCREENINFO, &var);
	if (ret == 0)
		ret = ioctl(fd, FBIOGET_FSCREENINFO, &fix);
	close(fd);
	if (ret < 0)
		return true;
	return fix.smem_start != fb->fix.smem_start ||
	       fix.smem_len != fb->fix.smem_len ||
	       fix.line_length != fb->fix.line_length ||
	       var.xres != fb->var.xres ||
	       var.yres != fb->var.yres ||
	       var.yres_virtual != fb->var.yres_virtual;
}

static double monotonic_now(void)
{
	struct timespec ts;

	clock_gettime(CLOCK_MONOTONIC, &ts);
	return (double)ts.tv_sec + (double)ts.tv_nsec / 1e9;
}

static int drm_ioctl(int fd, unsigned long request, void *arg)
{
	int ret;

	do {
		ret = ioctl(fd, request, arg);
	} while (ret < 0 && errno == EINTR);
	return ret;
}

static int drm_get_plane_fb(int fd, uint32_t crtc_id, uint32_t *out)
{
	struct drm_mode_get_plane_res res = {0};
	struct drm_mode_get_plane plane;
	uint32_t *ids;
	unsigned int i;
	int found = 0;

	if (drm_ioctl(fd, DRM_IOCTL_MODE_GETPLANERESOURCES, &res) < 0 ||
	    !res.count_planes)
		return -1;
	ids = calloc(res.count_planes, sizeof(*ids));
	if (!ids)
		return -1;
	res.plane_id_ptr = (uintptr_t)ids;
	if (drm_ioctl(fd, DRM_IOCTL_MODE_GETPLANERESOURCES, &res) < 0)
		goto out;
	for (i = 0; i < res.count_planes; i++) {
		memset(&plane, 0, sizeof(plane));
		plane.plane_id = ids[i];
		if (drm_ioctl(fd, DRM_IOCTL_MODE_GETPLANE, &plane) < 0)
			continue;
		if (plane.crtc_id == crtc_id && plane.fb_id) {
			*out = plane.fb_id;
			found = 1;
			break;
		}
	}
out:
	free(ids);
	return found ? 0 : -1;
}

/*
 * The Type-C mux can cycle through SAFE after the first DP mode is set.
 * A CRTC disable/enable after the mux settles makes the DP encoder train
 * the link again; otherwise the connector reports "connected" but the
 * monitor receives no pixels.
 */
static int drm_force_modeset(void)
{
	struct drm_mode_card_res res = {0};
	struct drm_mode_crtc crtc;
	struct drm_mode_modeinfo mode = {0};
	uint32_t *connectors = NULL;
	uint32_t *crtcs = NULL;
	uint32_t *encoders = NULL;
	uint32_t connector_id = 0;
	uint32_t crtc_id = 0;
	uint32_t fb_id = 0;
	int fd = -1;
	int ret = -1;
	unsigned int i;
	bool master = false;

	fd = open("/dev/dri/card0", O_RDWR | O_CLOEXEC);
	if (fd < 0) {
		fprintf(stderr, "boot splash: cannot open card0: %s\n",
			strerror(errno));
		return -1;
	}
	if (drm_ioctl(fd, DRM_IOCTL_SET_MASTER, NULL) < 0) {
		fprintf(stderr, "boot splash: cannot become DRM master: %s\n",
			strerror(errno));
		goto out;
	}
	master = true;
	if (drm_ioctl(fd, DRM_IOCTL_MODE_GETRESOURCES, &res) < 0)
		goto out;
	if (!res.count_connectors || !res.count_crtcs)
		goto out;
	connectors = calloc(res.count_connectors, sizeof(*connectors));
	crtcs = calloc(res.count_crtcs, sizeof(*crtcs));
	encoders = calloc(res.count_encoders, sizeof(*encoders));
	if (!connectors || !crtcs || !encoders)
		goto out;
	res.connector_id_ptr = (uintptr_t)connectors;
	res.crtc_id_ptr = (uintptr_t)crtcs;
	res.encoder_id_ptr = (uintptr_t)encoders;
	if (drm_ioctl(fd, DRM_IOCTL_MODE_GETRESOURCES, &res) < 0)
		goto out;

	for (i = 0; i < res.count_connectors; i++) {
		struct drm_mode_get_connector conn = {0};
		uint32_t id = connectors[i];

		conn.connector_id = id;
		if (drm_ioctl(fd, DRM_IOCTL_MODE_GETCONNECTOR, &conn) < 0)
			continue;
		if (conn.connection == DRM_MODE_CONNECTED && conn.count_modes) {
			connector_id = id;
			break;
		}
	}
	if (!connector_id)
		goto out;

	for (i = 0; i < res.count_crtcs; i++) {
		memset(&crtc, 0, sizeof(crtc));
		crtc.crtc_id = crtcs[i];
		if (drm_ioctl(fd, DRM_IOCTL_MODE_GETCRTC, &crtc) < 0)
			continue;
		if (crtc.mode_valid && crtc.fb_id) {
			crtc_id = crtc.crtc_id;
			fb_id = crtc.fb_id;
			memcpy(&mode, &crtc.mode, sizeof(mode));
			break;
		}
	}
	if (!crtc_id)
		goto out;
	if (!fb_id && drm_get_plane_fb(fd, crtc_id, &fb_id) < 0)
		goto out;

	fprintf(stderr,
		"boot splash: forcing modeset conn=%u crtc=%u fb=%u mode=%s\n",
		connector_id, crtc_id, fb_id, mode.name);
	memset(&crtc, 0, sizeof(crtc));
	crtc.crtc_id = crtc_id;
	if (drm_ioctl(fd, DRM_IOCTL_MODE_SETCRTC, &crtc) < 0)
		goto out;
	usleep(150000);
	memset(&crtc, 0, sizeof(crtc));
	crtc.crtc_id = crtc_id;
	crtc.fb_id = fb_id;
	crtc.set_connectors_ptr = (uintptr_t)&connector_id;
	crtc.count_connectors = 1;
	crtc.x = 0;
	crtc.y = 0;
	crtc.mode_valid = 1;
	memcpy(&crtc.mode, &mode, sizeof(mode));
	if (drm_ioctl(fd, DRM_IOCTL_MODE_SETCRTC, &crtc) < 0) {
		fprintf(stderr, "boot splash: modeset failed: %s\n",
			strerror(errno));
		goto out;
	}
	ret = 0;
out:
	if (master)
		drm_ioctl(fd, DRM_IOCTL_DROP_MASTER, NULL);
	if (fd >= 0)
		close(fd);
	free(connectors);
	free(crtcs);
	free(encoders);
	return ret;
}

static void wait_for_dp_mux(void)
{
	char path[PATH_MAX] = "";
	char state[64];
	glob_t matches;
	double stable_since = -1.0;
	int i;

	memset(&matches, 0, sizeof(matches));
	if (glob("/sys/devices/platform/*phy_switcher/debug/mux", 0, NULL,
		 &matches) == 0 && matches.gl_pathc > 0) {
		snprintf(path, sizeof(path), "%s", matches.gl_pathv[0]);
	}
	globfree(&matches);
	if (!path[0])
		return;

	for (i = 0; i < 80; i++) {
		FILE *file = fopen(path, "re");
		bool dp = false;

		if (file) {
			if (fgets(state, sizeof(state), file)) {
				state[strcspn(state, "\r\n")] = '\0';
				dp = strcmp(state, "STATE_DP_D") == 0;
			}
			fclose(file);
		}
		if (dp) {
			if (stable_since < 0.0)
				stable_since = monotonic_now();
			else if (monotonic_now() - stable_since >= 1.2)
				return;
		} else {
			stable_since = -1.0;
		}
		usleep(100000);
	}
	fprintf(stderr, "boot splash: DP mux did not settle in 8 s\n");
}

static void sleep_until(double deadline)
{
	struct timespec ts;
	double now = monotonic_now();
	double delta = deadline - now;

	if (delta <= 0)
		return;
	ts.tv_sec = (time_t)delta;
	ts.tv_nsec = (long)((delta - (double)ts.tv_sec) * 1e9);
	clock_nanosleep(CLOCK_MONOTONIC, 0, &ts, NULL);
}

static int systemd_active(const char *unit)
{
	pid_t pid;
	int status = 0;
	pid_t waited;

	pid = fork();
	if (pid < 0)
		return 0;
	if (pid == 0) {
		int fd = open("/dev/null", O_WRONLY);
		if (fd >= 0) {
			dup2(fd, STDOUT_FILENO);
			dup2(fd, STDERR_FILENO);
			if (fd > STDERR_FILENO)
				close(fd);
		}
		execl("/usr/bin/systemctl", "systemctl", "is-active",
		      "--quiet", unit, (char *)NULL);
		execl("/bin/systemctl", "systemctl", "is-active", "--quiet",
		      unit, (char *)NULL);
		_exit(127);
	}
	do {
		waited = waitpid(pid, &status, 0);
	} while (waited < 0 && errno == EINTR);
	if (waited < 0)
		return 0;
	return WIFEXITED(status) && WEXITSTATUS(status) == 0;
}

static void on_signal(int sig)
{
	(void)sig;
	stop_requested = 1;
}

static int run_boot(framebuffer_t *fb, bool demo)
{
	double start = monotonic_now();
	double next = start;
	double ready_at = -1.0;
	double last_poll = start;
	double last_fb_poll = start;
	double stable_since = start;
	int frame = 0;

	make_background(&fb->bg);
	memcpy(fb->fb.pixels, fb->bg.pixels,
	       (size_t)fb->fb.stride * fb->fb.h);
	fprintf(stderr,
		"boot splash: fb %dx%d virtual=%dx%d stride=%d smem=%#lx len=%lu\n",
		fb->fb.w, fb->fb.h, fb->var.xres_virtual,
		fb->var.yres_virtual, fb->fb.stride,
		(unsigned long)fb->fix.smem_start,
		(unsigned long)fb->fix.smem_len);
	while (!stop_requested) {
		double now = monotonic_now();
		double elapsed = now - start;

		if (!demo && now - last_fb_poll >= 0.4) {
			last_fb_poll = now;
			if (fb->fd < 0 || framebuffer_changed(fb)) {
				close_framebuffer(fb);
				if (open_framebuffer(fb) == 0) {
					make_background(&fb->bg);
					memcpy(fb->fb.pixels, fb->bg.pixels,
					       (size_t)fb->fb.stride * fb->fb.h);
					stable_since = now;
					fprintf(stderr,
						"boot splash: remapped fb %dx%d smem=%#lx len=%lu\n",
						fb->fb.w, fb->fb.h,
						(unsigned long)fb->fix.smem_start,
						(unsigned long)fb->fix.smem_len);
				} else {
					fprintf(stderr,
						"boot splash: waiting for fb0: %s\n",
						strerror(errno));
				}
			}
		}
		if (fb->fd < 0)
			goto sleep_frame;
		if (!demo && ready_at < 0.0 && elapsed >= 1.0 &&
		    now - last_poll >= 0.75) {
			last_poll = now;
			if (systemd_active("multi-user.target") && elapsed >= 2.5)
				ready_at = now;
		}
		if (demo && ready_at < 0.0 && elapsed >= 12.0)
			ready_at = now;
		if (!demo && ready_at < 0.0 && elapsed >= 35.0)
			ready_at = now;
		draw_boot_frame(&fb->fb, &fb->bg, elapsed,
				ready_at < 0.0 ? -1.0 : now - ready_at);
		__sync_synchronize();
		frame++;
		if (ready_at >= 0.0 && now - ready_at >= 2.2 &&
		    now - stable_since >= 2.0)
			break;
sleep_frame:
		next += 1.0 / 30.0;
		if (next < now - 0.1)
			next = now + 1.0 / 30.0;
		sleep_until(next);
	}
	return frame > 0 ? 0 : 1;
}

static int run_test(framebuffer_t *fb)
{
	make_background(&fb->bg);
	memcpy(fb->fb.pixels, fb->bg.pixels,
	       (size_t)fb->fb.stride * fb->fb.h);
	draw_test_frame(&fb->fb);
	__sync_synchronize();
	return 0;
}

static int run_shutdown(framebuffer_t *fb)
{
	double start = monotonic_now();
	double next = start;
	double duration = 2.4;

	make_background(&fb->bg);
	memcpy(fb->fb.pixels, fb->bg.pixels,
	       (size_t)fb->fb.stride * fb->fb.h);
	while (!stop_requested) {
		double now = monotonic_now();
		double p = (now - start) / duration;

		if (p > 1.0)
			p = 1.0;
		draw_shutdown_frame(&fb->fb, &fb->bg, p);
		__sync_synchronize();
		if (p >= 1.0)
			break;
		next += 1.0 / 30.0;
		if (next < now - 0.1)
			next = now + 1.0 / 30.0;
		sleep_until(next);
	}
	return 0;
}

static void print_info(const framebuffer_t *fb)
{
	printf("fb0: %ux%u, virtual=%ux%u, bpp=%u, stride=%u, yoffset=%u\n",
	       fb->var.xres, fb->var.yres, fb->var.xres_virtual,
	       fb->var.yres_virtual, fb->var.bits_per_pixel,
	       fb->fix.line_length, fb->var.yoffset);
	printf("bits: red=%u@%u green=%u@%u blue=%u@%u\n",
	       fb->var.red.length, fb->var.red.offset,
	       fb->var.green.length, fb->var.green.offset,
	       fb->var.blue.length, fb->var.blue.offset);
	printf("mem: smem_start=%#lx smem_len=%lu\n",
	       (unsigned long)fb->fix.smem_start,
	       (unsigned long)fb->fix.smem_len);
}

static int selftest(void)
{
	uint8_t *buf;
	canvas_t c;
	canvas_t bg;
	unsigned long sum1 = 0;
	unsigned long sum2 = 0;
	int i;

	if (text_width("A7S", 4, 8) != 76)
		return 1;
	buf = calloc(1, 320 * 180 * 4);
	if (!buf)
		return 1;
	c.pixels = buf;
	c.w = 320;
	c.h = 180;
	c.stride = 320 * 4;
	c.red = (struct fb_bitfield){16, 8, 0};
	c.green = (struct fb_bitfield){8, 8, 0};
	c.blue = (struct fb_bitfield){0, 8, 0};
	bg = c;
	bg.pixels = malloc(320 * 180 * 4);
	if (!bg.pixels) {
		free(buf);
		return 1;
	}
	make_background(&bg);
	memcpy(c.pixels, bg.pixels, 320 * 180 * 4);
	draw_boot_frame(&c, &bg, 1.5, -1.0);
	for (i = 0; i < 320 * 180; i++)
		sum1 += ((uint32_t *)c.pixels)[i];
	draw_boot_frame(&c, &bg, 2.7, -1.0);
	for (i = 0; i < 320 * 180; i++)
		sum2 += ((uint32_t *)c.pixels)[i];
	draw_test_frame(&c);
	draw_shutdown_frame(&c, &bg, 0.5);
	put_pixel(&c, -1, -1, 0);
	put_pixel(&c, 320, 180, 0);
	free(bg.pixels);
	free(buf);
	return sum1 == 0 || sum2 == 0 ? 1 : 0;
}

static int render_ppm(const char *path, bool boot_frame)
{
	uint8_t *pixels;
	uint8_t *background;
	canvas_t c;
	canvas_t bg;
	FILE *file;
	int width = 1920;
	int height = 1080;
	int y;

	pixels = calloc(1, (size_t)width * height * 4);
	background = malloc((size_t)width * height * 4);
	if (!pixels || !background) {
		free(pixels);
		free(background);
		return 1;
	}
	c.pixels = pixels;
	c.w = width;
	c.h = height;
	c.stride = width * 4;
	c.red = (struct fb_bitfield){16, 8, 0};
	c.green = (struct fb_bitfield){8, 8, 0};
	c.blue = (struct fb_bitfield){0, 8, 0};
	bg = c;
	bg.pixels = background;
	make_background(&bg);
	memcpy(c.pixels, bg.pixels, (size_t)width * height * 4);
	if (boot_frame)
		draw_boot_frame(&c, &bg, 5.2, -1.0);
	else
		draw_test_frame(&c);
	file = fopen(path, "wb");
	if (!file) {
		free(background);
		free(pixels);
		return 1;
	}
	fprintf(file, "P6\n%d %d\n255\n", width, height);
	for (y = 0; y < height; y++) {
		uint32_t *row = (uint32_t *)(pixels + (size_t)y * c.stride);
		int x;
		for (x = 0; x < width; x++) {
			unsigned char rgb_out[3];
			rgb_out[0] = (unsigned char)channel(row[x], &c.red);
			rgb_out[1] = (unsigned char)channel(row[x], &c.green);
			rgb_out[2] = (unsigned char)channel(row[x], &c.blue);
			if (fwrite(rgb_out, 1, 3, file) != 3) {
				fclose(file);
				free(background);
				free(pixels);
				return 1;
			}
		}
	}
	fclose(file);
	free(background);
	free(pixels);
	return 0;
}

static void usage(const char *name)
{
	fprintf(stderr,
		"usage: %s --boot|--demo|--test|--retrain|--shutdown|--info|--selftest\n"
		"       %s --render-test|--render-boot FILE.ppm\n",
		name, name);
}

int main(int argc, char **argv)
{
	framebuffer_t fb;
	const char *mode;
	struct sigaction sa;
	int rc;

	if (argc == 3) {
		if (strcmp(argv[1], "--render-test") == 0)
			return render_ppm(argv[2], false);
		if (strcmp(argv[1], "--render-boot") == 0)
			return render_ppm(argv[2], true);
		usage(argv[0]);
		return 2;
	}
	if (argc != 2) {
		usage(argv[0]);
		return 2;
	}
	mode = argv[1];
	if (strcmp(mode, "--selftest") == 0)
		return selftest();
	if (strcmp(mode, "--info") != 0 && strcmp(mode, "--test") != 0 &&
	    strcmp(mode, "--boot") != 0 && strcmp(mode, "--demo") != 0 &&
	    strcmp(mode, "--retrain") != 0 &&
	    strcmp(mode, "--shutdown") != 0) {
		usage(argv[0]);
		return 2;
	}
	if (strcmp(mode, "--retrain") == 0)
		return drm_force_modeset() == 0 ? 0 : 1;
	if (strcmp(mode, "--boot") == 0 || strcmp(mode, "--demo") == 0) {
		wait_for_dp_mux();
		if (drm_force_modeset() < 0)
			fprintf(stderr, "boot splash: continuing without retrain\n");
		usleep(100000);
	}
	if (open_framebuffer(&fb) < 0) {
		fprintf(stderr, "%s: cannot open /dev/fb0: %s\n", argv[0],
			strerror(errno));
		return 1;
	}
	if (strcmp(mode, "--info") == 0) {
		print_info(&fb);
		close_framebuffer(&fb);
		return 0;
	}
	memset(&sa, 0, sizeof(sa));
	sa.sa_handler = on_signal;
	sigaction(SIGINT, &sa, NULL);
	sigaction(SIGTERM, &sa, NULL);
	sigaction(SIGHUP, &sa, NULL);
	if (strcmp(mode, "--test") == 0)
		rc = run_test(&fb);
	else if (strcmp(mode, "--boot") == 0 || strcmp(mode, "--demo") == 0)
		rc = run_boot(&fb, strcmp(mode, "--demo") == 0);
	else
		rc = run_shutdown(&fb);
	close_framebuffer(&fb);
	return rc;
}
