/*
 * a7s-boot-splash - small dependency-free framebuffer boot animation.
 *
 * The persistent display watcher owns its scanout buffer and yields to other
 * DRM clients. The framebuffer interface remains available for shutdown.
 */
#define _GNU_SOURCE

#include <errno.h>
#include <arpa/inet.h>
#include <fcntl.h>
#include <glob.h>
#include <ifaddrs.h>
#include <linux/fb.h>
#include <limits.h>
#include <math.h>
#include <net/if.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/file.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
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

enum boot_state {
	BOOT_STARTING,
	BOOT_STARTED,
	BOOT_DEGRADED,
	BOOT_TIMEOUT,
};

struct system_status {
	enum boot_state boot;
	int ssh;
	char address[INET_ADDRSTRLEN];
	char medium[12];
};

enum display_state {
	DISPLAY_DISCONNECTED,
	DISPLAY_SETTLING,
	DISPLAY_BUSY,
	DISPLAY_ACTIVE,
	DISPLAY_RETRY,
	DISPLAY_FAILED,
};

struct output_snapshot {
	uint32_t connector_id;
	uint32_t crtc_id;
	bool connected;
	bool mux_ready;
	uint64_t signature;
	struct drm_mode_modeinfo mode;
};

enum display_presentation {
	PRESENT_WATCH,
	PRESENT_DEMO,
	PRESENT_TEST,
};

struct display_monitor {
	enum display_state state;
	uint64_t signature;
	double changed_at;
	double retry_at;
	unsigned int attempts;
	double animation_started;
	bool animation;
	struct system_status drawn;
};

struct display_buffer {
	int fd;
	uint32_t handle;
	uint32_t framebuffer;
	uint32_t crtc_id;
	size_t size;
	canvas_t canvas;
	canvas_t background;
};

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

static int systemd_query(const char *verb, const char *unit)
{
	pid_t pid;
	int status = 0;
	pid_t waited;
	double deadline = monotonic_now() + 1.0;

	pid = fork();
	if (pid < 0)
		return -1;
	if (pid == 0) {
		int fd = open("/dev/null", O_WRONLY);
		if (fd >= 0) {
			dup2(fd, STDOUT_FILENO);
			dup2(fd, STDERR_FILENO);
			if (fd > STDERR_FILENO)
				close(fd);
		}
		execl("/usr/bin/systemctl", "systemctl", verb,
		      "--quiet", unit, (char *)NULL);
		execl("/bin/systemctl", "systemctl", verb, "--quiet",
		      unit, (char *)NULL);
		_exit(127);
	}
	while ((waited = waitpid(pid, &status, WNOHANG)) == 0 ||
	       (waited < 0 && errno == EINTR)) {
		if (monotonic_now() >= deadline) {
			kill(pid, SIGKILL);
			while (waitpid(pid, &status, 0) < 0 && errno == EINTR)
				;
			return -1;
		}
		usleep(10000);
	}
	if (waited < 0 || !WIFEXITED(status))
		return -1;
	if (WEXITSTATUS(status) == 0)
		return 1;
	return WEXITSTATUS(status) == 1 || WEXITSTATUS(status) == 3 ? 0 : -1;
}

static int systemd_active(const char *unit)
{
	return systemd_query("is-active", unit);
}

static void on_signal(int sig)
{
	(void)sig;
	stop_requested = 1;
}

static enum boot_state boot_state_from(int started, int failed, double elapsed)
{
	if (started > 0)
		return failed > 0 ? BOOT_DEGRADED : BOOT_STARTED;
	return elapsed >= 35.0 ? BOOT_TIMEOUT : BOOT_STARTING;
}

static const char *boot_state_label(enum boot_state state)
{
	static const char *const labels[] = {
		"SYSTEM STARTING", "SYSTEM STARTED", "SERVICE FAILED", "STARTUP TIMEOUT"
	};
	return labels[state];
}

static void read_system_status(struct system_status *status, double elapsed)
{
	struct ifaddrs *addresses = NULL;
	struct ifaddrs *address;
	struct stat root;
	char link[PATH_MAX], target[PATH_MAX];
	ssize_t length;
	int started = systemd_active("multi-user.target");
	int failed = systemd_query("is-failed", NULL);

	memset(status, 0, sizeof(*status));
	status->boot = boot_state_from(started, failed, elapsed);
	status->ssh = systemd_active("ssh.service");
	strcpy(status->medium, "UNKNOWN");
	if (stat("/", &root) == 0) {
		snprintf(link, sizeof(link), "/sys/dev/block/%u:%u",
			 major(root.st_dev), minor(root.st_dev));
		length = readlink(link, target, sizeof(target) - 1);
		if (length > 0) {
			target[length] = 0;
			if (strstr(target, "4022000"))
				strcpy(status->medium, "EMMC");
			else if (strstr(target, "4020000"))
				strcpy(status->medium, "SD");
		}
	}
	if (getifaddrs(&addresses) != 0)
		return;
	for (address = addresses; address; address = address->ifa_next) {
		const struct sockaddr_in *ipv4;

		if (!address->ifa_addr || address->ifa_addr->sa_family != AF_INET ||
		    !(address->ifa_flags & IFF_UP) ||
		    (address->ifa_flags & IFF_LOOPBACK))
			continue;
		ipv4 = (const struct sockaddr_in *)address->ifa_addr;
		if (!inet_ntop(AF_INET, &ipv4->sin_addr, status->address,
			       sizeof(status->address)))
			continue;
		break;
	}
	freeifaddrs(addresses);
}

static void draw_fitted_line(canvas_t *c, int y, const char *text, int scale,
			     uint32_t color)
{
	while (scale > 1 && text_width(text, scale, scale) > c->w * 9 / 10)
		scale--;
	draw_text_center(c, y, text, scale, scale, color);
}

static void draw_status(canvas_t *c, const canvas_t *bg,
			const struct system_status *status)
{
	char line[80];
	int scale = c->h / 160;
	int small = c->h / 220;
	uint32_t cyan = rgb(c, 54, 213, 226);
	uint32_t warm = rgb(c, 250, 244, 232);
	uint32_t amber = rgb(c, 255, 142, 62);
	uint32_t muted = rgb(c, 147, 170, 178);

	if (scale < 1)
		scale = 1;
	if (small < 1)
		small = 1;
	memcpy(c->pixels, bg->pixels, (size_t)c->stride * c->h);
	draw_big_text(c, (c->w - big_text_width(scale * 2, scale * 4)) / 2,
		      c->h * 15 / 100, scale * 2, scale * 4, warm);
	draw_fitted_line(c, c->h * 43 / 100, boot_state_label(status->boot),
			 scale, status->boot == BOOT_STARTED ? cyan : amber);
	snprintf(line, sizeof(line), "BOOT MEDIUM  %s", status->medium);
	draw_fitted_line(c, c->h * 57 / 100, line, small, muted);
	if (status->address[0])
		snprintf(line, sizeof(line), "IP  %s", status->address);
	else
		strcpy(line, "NETWORK OFFLINE");
	draw_fitted_line(c, c->h * 67 / 100, line, small, warm);
	strcpy(line, status->ssh > 0 ? "SSH SERVICE ACTIVE" :
		   status->ssh == 0 ? "SSH SERVICE INACTIVE" : "SSH STATE UNKNOWN");
	draw_fitted_line(c, c->h * 77 / 100, line, small,
			 status->ssh > 0 ? cyan : amber);
	draw_corner_marks(c, rgb(c, 47, 74, 82));
}

static uint64_t signature_bytes(uint64_t value, const void *data, size_t size)
{
	const unsigned char *bytes = data;
	size_t i;

	for (i = 0; i < size; i++)
		value = (value ^ bytes[i]) * UINT64_C(1099511628211);
	return value;
}

static void read_output_signature(struct output_snapshot *out)
{
	glob_t paths = {0};
	uint64_t hash = UINT64_C(1469598103934665603);
	size_t i;

	out->mux_ready = true;
	if (glob("/sys/devices/platform/*phy_switcher/debug/mux", 0, NULL,
		 &paths) == 0 && paths.gl_pathc) {
		char state[64] = "";
		FILE *file = fopen(paths.gl_pathv[0], "re");
		if (file) {
			if (!fgets(state, sizeof(state), file))
				state[0] = '\0';
			fclose(file);
		}
		state[strcspn(state, "\r\n")] = 0;
		out->mux_ready = strcmp(state, "STATE_DP_D") == 0;
		hash = signature_bytes(hash, state, strlen(state));
	}
	globfree(&paths);
	memset(&paths, 0, sizeof(paths));
	if (glob("/sys/class/drm/card0-*/edid", 0, NULL, &paths) == 0) {
		for (i = 0; i < paths.gl_pathc; i++) {
			unsigned char bytes[4096];
			FILE *file = fopen(paths.gl_pathv[i], "re");
			size_t size;
			if (!file)
				continue;
			size = fread(bytes, 1, sizeof(bytes), file);
			fclose(file);
			hash = signature_bytes(hash, bytes, size);
		}
	}
	globfree(&paths);
	hash = signature_bytes(hash, &out->connector_id, sizeof(out->connector_id));
	hash = signature_bytes(hash, &out->mode, sizeof(out->mode));
	out->signature = hash;
}

static int query_output(int fd, struct output_snapshot *out, bool probe)
{
	struct drm_mode_card_res res = {0};
	uint32_t fbs[64], connectors[64], crtcs[32], encoders[64];
	unsigned int i;

	memset(out, 0, sizeof(*out));
	/* Supply every output array with its capacity: the kernel copies an id
	 * whenever the capacity is nonzero and rejects a NULL destination with
	 * EFAULT (encoder ids in particular). */
	res.fb_id_ptr = (uintptr_t)fbs;
	res.crtc_id_ptr = (uintptr_t)crtcs;
	res.connector_id_ptr = (uintptr_t)connectors;
	res.encoder_id_ptr = (uintptr_t)encoders;
	res.count_fbs = 64;
	res.count_crtcs = 32;
	res.count_connectors = 64;
	res.count_encoders = 64;
	if (drm_ioctl(fd, DRM_IOCTL_MODE_GETRESOURCES, &res) < 0)
		return -1;
	if (res.count_fbs > 64 || res.count_connectors > 64 ||
	    res.count_crtcs > 32 || res.count_encoders > 64)
		return -1;
	for (i = 0; i < res.count_connectors; i++) {
		struct drm_mode_get_connector conn = {0};
		struct drm_mode_modeinfo modes[256] = {0};
		uint32_t encs[64];
		uint32_t mode_count, encoder_count;
		unsigned int j;

		/* A zero mode count asks the DRM master to probe the connector.
		 * Any other count reads the cached status without touching the
		 * sink, so a non-probing poll stays side-effect free. */
		conn.connector_id = connectors[i];
		conn.count_modes = probe ? 0 : 1;
		conn.modes_ptr = (uintptr_t)modes;
		if (drm_ioctl(fd, DRM_IOCTL_MODE_GETCONNECTOR, &conn) < 0 ||
		    conn.connection != DRM_MODE_CONNECTED || !conn.count_modes ||
		    conn.count_modes > 256 || conn.count_encoders > 64 ||
		    conn.connector_type == 18)
			continue;
		mode_count = conn.count_modes;
		encoder_count = conn.count_encoders;
		/* Fresh request: reuse only the counts, never the response fields
		 * (count_props in the response would demand a NULL properties
		 * buffer and fail with EFAULT). */
		memset(&conn, 0, sizeof(conn));
		conn.connector_id = connectors[i];
		conn.modes_ptr = (uintptr_t)modes;
		conn.count_modes = mode_count;
		if (encoder_count) {
			conn.encoders_ptr = (uintptr_t)encs;
			conn.count_encoders = encoder_count;
		}
		if (drm_ioctl(fd, DRM_IOCTL_MODE_GETCONNECTOR, &conn) < 0 ||
		    !conn.count_modes || conn.count_modes > 256 || conn.count_encoders > 64)
			continue;
		out->mode = modes[0];
		for (j = 0; j < conn.count_modes; j++) {
			if (modes[j].type & DRM_MODE_TYPE_PREFERRED) {
				out->mode = modes[j];
				break;
			}
		}
		if (!out->mode.hdisplay || !out->mode.vdisplay ||
		    out->mode.hdisplay > 8192 || out->mode.vdisplay > 8192)
			continue;
		for (j = 0; j < conn.count_encoders; j++) {
			struct drm_mode_get_encoder enc = {0};
			unsigned int k;
			enc.encoder_id = encs[j];
			if (drm_ioctl(fd, DRM_IOCTL_MODE_GETENCODER, &enc) < 0)
				continue;
			for (k = 0; k < res.count_crtcs; k++) {
				if ((enc.possible_crtcs & (1U << k)) &&
				    (!out->crtc_id || enc.crtc_id == crtcs[k]))
					out->crtc_id = crtcs[k];
			}
		}
		if (!out->crtc_id)
			continue;
		out->connector_id = conn.connector_id;
		out->connected = true;
		break;
	}
	read_output_signature(out);
	return 0;
}

static bool display_modeset_due(struct display_monitor *monitor,
			       const struct output_snapshot *out, double now)
{
	if (!out->connected) {
		monitor->state = DISPLAY_DISCONNECTED;
		monitor->signature = 0;
		monitor->attempts = 0;
		monitor->animation = false;
		return false;
	}
	if (monitor->signature != out->signature) {
		monitor->signature = out->signature;
		monitor->changed_at = now;
		monitor->retry_at = now;
		monitor->attempts = 0;
		monitor->state = DISPLAY_SETTLING;
	}
	if (!out->mux_ready || now - monitor->changed_at < 1.2)
		return false;
	if (monitor->state == DISPLAY_ACTIVE)
		return false;
	if (monitor->attempts >= 5) {
		monitor->state = DISPLAY_FAILED;
		return false;
	}
	return now >= monitor->retry_at;
}

static void destroy_display_buffer(struct display_buffer *buffer)
{
	if (buffer->canvas.pixels)
		munmap(buffer->canvas.pixels, buffer->size);
	free(buffer->background.pixels);
	if (buffer->framebuffer)
		drm_ioctl(buffer->fd, DRM_IOCTL_MODE_RMFB, &buffer->framebuffer);
	if (buffer->handle) {
		struct drm_mode_destroy_dumb destroy = {.handle = buffer->handle};
		drm_ioctl(buffer->fd, DRM_IOCTL_MODE_DESTROY_DUMB, &destroy);
	}
	memset(buffer, 0, sizeof(*buffer));
	buffer->fd = -1;
}

static int create_display_buffer(struct display_buffer *buffer, int fd,
				const struct output_snapshot *out)
{
	struct drm_mode_create_dumb create = {
		.width = out->mode.hdisplay, .height = out->mode.vdisplay, .bpp = 32
	};
	struct drm_mode_map_dumb map = {0};
	struct drm_mode_fb_cmd fb = {0};
	void *pixels;

	memset(buffer, 0, sizeof(*buffer));
	buffer->fd = fd;
	if (drm_ioctl(fd, DRM_IOCTL_MODE_CREATE_DUMB, &create) < 0)
		return -1;
	buffer->handle = create.handle;
	if (create.pitch < create.width * 4 || create.size > SIZE_MAX ||
	    create.size < (uint64_t)create.pitch * create.height)
		goto fail;
	buffer->size = (size_t)create.size;
	fb.width = create.width;
	fb.height = create.height;
	fb.pitch = create.pitch;
	fb.bpp = 32;
	fb.depth = 24;
	fb.handle = create.handle;
	if (drm_ioctl(fd, DRM_IOCTL_MODE_ADDFB, &fb) < 0)
		goto fail;
	buffer->framebuffer = fb.fb_id;
	map.handle = create.handle;
	if (drm_ioctl(fd, DRM_IOCTL_MODE_MAP_DUMB, &map) < 0)
		goto fail;
	pixels = mmap(NULL, buffer->size, PROT_READ | PROT_WRITE,
		      MAP_SHARED, fd, (off_t)map.offset);
	if (pixels == MAP_FAILED)
		goto fail;
	buffer->canvas = (canvas_t) {
		.pixels = pixels, .w = create.width, .h = create.height,
		.stride = create.pitch, .red = {16, 8, 0},
		.green = {8, 8, 0}, .blue = {0, 8, 0}
	};
	buffer->background = buffer->canvas;
	buffer->background.pixels = calloc(1, buffer->size);
	if (!buffer->background.pixels)
		goto fail;
	make_background(&buffer->background);
	buffer->crtc_id = out->crtc_id;
	return 0;
fail:
	destroy_display_buffer(buffer);
	return -1;
}

static int activate_display(struct display_buffer *buffer, int fd,
			    const struct output_snapshot *out,
			    const struct system_status *status)
{
	struct display_buffer fresh;
	struct drm_mode_crtc crtc = {.crtc_id = out->crtc_id};
	struct drm_mode_crtc previous = {.crtc_id = out->crtc_id};
	uint32_t connector = out->connector_id;
	bool disabled = false;

	(void)drm_ioctl(fd, DRM_IOCTL_MODE_GETCRTC, &previous);
	if (create_display_buffer(&fresh, fd, out) < 0)
		return -1;
	draw_status(&fresh.canvas, &fresh.background, status);
	__sync_synchronize();
	if (drm_ioctl(fd, DRM_IOCTL_MODE_SETCRTC, &crtc) < 0)
		goto fail;
	disabled = true;
	usleep(150000);
	crtc.fb_id = fresh.framebuffer;
	crtc.set_connectors_ptr = (uintptr_t)&connector;
	crtc.count_connectors = 1;
	crtc.mode_valid = 1;
	crtc.mode = out->mode;
	if (drm_ioctl(fd, DRM_IOCTL_MODE_SETCRTC, &crtc) < 0)
		goto fail;
	destroy_display_buffer(buffer);
	*buffer = fresh;
	fprintf(stderr, "display: modeset connector=%u crtc=%u mode=%s\n",
		out->connector_id, out->crtc_id, out->mode.name);
	return 0;
fail:
	if (disabled && previous.mode_valid && previous.fb_id) {
		previous.set_connectors_ptr = (uintptr_t)&connector;
		previous.count_connectors = 1;
		(void)drm_ioctl(fd, DRM_IOCTL_MODE_SETCRTC, &previous);
	}
	destroy_display_buffer(&fresh);
	return -1;
}

static bool display_buffer_scanned(int fd, const struct display_buffer *buffer)
{
	struct drm_mode_crtc crtc = {.crtc_id = buffer->crtc_id};
	return buffer->framebuffer &&
	       drm_ioctl(fd, DRM_IOCTL_MODE_GETCRTC, &crtc) == 0 &&
	       crtc.mode_valid && crtc.fb_id == buffer->framebuffer;
}

static void update_display(struct display_monitor *monitor,
			   struct display_buffer *buffer, int fd,
			   const struct output_snapshot *out,
			   const struct system_status *status, double now,
			   enum display_presentation presentation)
{
	bool due;
	bool busy;
	bool demo = presentation == PRESENT_DEMO;
	bool test = presentation == PRESENT_TEST;
	bool finite = presentation != PRESENT_WATCH;

	due = display_modeset_due(monitor, out, now);
	if (!out->connected)
		return;
	busy = monitor->state == DISPLAY_BUSY;
	if (drm_ioctl(fd, DRM_IOCTL_SET_MASTER, NULL) < 0) {
		monitor->state = DISPLAY_BUSY;
		monitor->animation = false;
		return;
	}
	if (busy) {
		if (display_buffer_scanned(fd, buffer))
			monitor->state = DISPLAY_ACTIVE;
		else {
			monitor->state = DISPLAY_RETRY;
			monitor->attempts = 0;
			monitor->retry_at = now;
		}
	}
	if (monitor->state == DISPLAY_ACTIVE &&
	    !display_buffer_scanned(fd, buffer)) {
		monitor->state = DISPLAY_RETRY;
		monitor->attempts = 0;
		monitor->retry_at = now;
	}
	due = display_modeset_due(monitor, out, now);
	if (due) {
		struct output_snapshot verified;
		if (query_output(fd, &verified, true) == 0 &&
		    verified.signature == out->signature &&
		    verified.connected && verified.mux_ready) {
			monitor->attempts++;
			if (activate_display(buffer, fd, &verified, status) == 0) {
				monitor->state = DISPLAY_ACTIVE;
				monitor->animation_started = now;
				monitor->animation = demo || status->boot == BOOT_STARTING;
				monitor->drawn = *status;
			} else {
				monitor->state = DISPLAY_RETRY;
				monitor->retry_at = now + 2.0;
				fprintf(stderr, "display: modeset attempt %u failed: %s\n",
					monitor->attempts, strerror(errno));
			}
		}
	}
	if (monitor->state == DISPLAY_ACTIVE &&
	    display_buffer_scanned(fd, buffer)) {
		if (test) {
			draw_test_frame(&buffer->canvas);
		} else if (monitor->animation && (demo || status->boot == BOOT_STARTING) &&
		    now - monitor->animation_started < 35.0) {
			draw_boot_frame(&buffer->canvas, &buffer->background,
					now - monitor->animation_started,
					demo && now - monitor->animation_started >= 12.0 ?
					now - monitor->animation_started - 12.0 : -1.0);
		} else if (monitor->animation || memcmp(status, &monitor->drawn, sizeof(*status))) {
			monitor->animation = false;
			draw_status(&buffer->canvas, &buffer->background, status);
			monitor->drawn = *status;
		}
	}
	__sync_synchronize();
	if (!finite)
		drm_ioctl(fd, DRM_IOCTL_DROP_MASTER, NULL);
}

static int poll_output(int fd, struct output_snapshot *out, bool probe)
{
	if (!probe)
		return query_output(fd, out, false);
	if (drm_ioctl(fd, DRM_IOCTL_SET_MASTER, NULL) == 0) {
		int ret = query_output(fd, out, true);
		drm_ioctl(fd, DRM_IOCTL_DROP_MASTER, NULL);
		return ret;
	}
	return query_output(fd, out, false);
}

static int run_watch(const char *mode)
{
	struct display_buffer buffer = {.fd = -1};
	struct display_monitor monitor = {0};
	struct system_status status = {0};
	struct output_snapshot out = {0};
	double start = monotonic_now();
	double last_status = -10.0;
	double last_output = -10.0;
	int fd = -1;
	bool demo = strcmp(mode, "--demo") == 0;
	bool test = strcmp(mode, "--test") == 0;
	bool finite = demo || test;
	bool was_connected = false;
	int lock = -1;

	if (!finite) {
		lock = open("/run/a7s-display.lock", O_CREAT | O_RDWR | O_CLOEXEC, 0600);
		if (lock < 0 || flock(lock, LOCK_EX | LOCK_NB) < 0) {
			fprintf(stderr, "display: watcher already running or lock unavailable\n");
			if (lock >= 0)
				close(lock);
			return 1;
		}
	}

	while (!stop_requested) {
		double now = monotonic_now();

		if (finite && now - start >= (demo ? 18.0 : 8.0))
			break;
		if (now - last_status >= (out.connected ? 2.0 : 30.0)) {
			read_system_status(&status, now - start);
			last_status = now;
		}
		if (fd < 0) {
			fd = open("/dev/dri/card0", O_RDWR | O_CLOEXEC);
			if (fd < 0)
				goto idle;
			drm_ioctl(fd, DRM_IOCTL_DROP_MASTER, NULL);
		}
		if (now - last_output >= 0.5) {
			last_output = now;
			if (poll_output(fd, &out,
					monitor.state != DISPLAY_ACTIVE) < 0)
				goto idle;
			if (out.connected && !was_connected)
				last_status = -10.0;
			was_connected = out.connected;
		}
		update_display(&monitor, &buffer, fd, &out, &status, now,
			       demo ? PRESENT_DEMO : test ? PRESENT_TEST : PRESENT_WATCH);
idle:
		sleep_until(monotonic_now() +
			    (monitor.animation ? 1.0 / 30.0 :
			     out.connected ? 0.5 : 1.0));
	}
	if (fd >= 0) {
		if (drm_ioctl(fd, DRM_IOCTL_SET_MASTER, NULL) == 0) {
			destroy_display_buffer(&buffer);
			drm_ioctl(fd, DRM_IOCTL_DROP_MASTER, NULL);
		} else {
			if (buffer.canvas.pixels)
				munmap(buffer.canvas.pixels, buffer.size);
			free(buffer.background.pixels);
		}
		close(fd);
	}
	if (lock >= 0)
		close(lock);
	return finite && monitor.state != DISPLAY_ACTIVE ? 1 : 0;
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

static int render_ppm(const char *path, int frame)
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
	if (frame >= 2) {
		struct system_status status = {
			.boot = frame == 2 ? BOOT_STARTED : BOOT_TIMEOUT,
			.ssh = frame == 2 ? 1 : 0,
			.address = "",
			.medium = "EMMC",
		};
		if (frame == 2)
			strcpy(status.address, "10.0.0.10");
		draw_status(&c, &bg, &status);
	} else if (frame)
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
		"usage: %s --watch|--boot|--demo|--test|--shutdown|--info|--status|--selftest\n"
		"       %s --render-test|--render-boot|--render-status|--render-timeout FILE.ppm\n",
		name, name);
}

int main(int argc, char **argv)
{
	framebuffer_t fb;
	const char *mode;
	struct sigaction sa;
	int master_fd = -1;
	int rc;

	if (argc == 3) {
		if (strcmp(argv[1], "--render-test") == 0)
			return render_ppm(argv[2], false);
		if (strcmp(argv[1], "--render-boot") == 0)
			return render_ppm(argv[2], true);
		if (strcmp(argv[1], "--render-status") == 0)
			return render_ppm(argv[2], 2);
		if (strcmp(argv[1], "--render-timeout") == 0)
			return render_ppm(argv[2], 3);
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
	if (strcmp(mode, "--status") == 0) {
		struct system_status status;
		double uptime = 0.0;
		FILE *file = fopen("/proc/uptime", "re");
		if (file) {
			if (fscanf(file, "%lf", &uptime) != 1)
				uptime = 0.0;
			fclose(file);
		}
		read_system_status(&status, uptime);
		printf("%s\nmedium=%s\nipv4=%s\nssh=%s\n",
		       boot_state_label(status.boot), status.medium,
		       status.address[0] ? status.address : "offline",
		       status.ssh > 0 ? "active" :
		       status.ssh == 0 ? "inactive" : "unknown");
		return 0;
	}
	if (strcmp(mode, "--info") != 0 && strcmp(mode, "--test") != 0 &&
	    strcmp(mode, "--boot") != 0 && strcmp(mode, "--watch") != 0 &&
	    strcmp(mode, "--demo") != 0 &&
	    strcmp(mode, "--shutdown") != 0) {
		usage(argv[0]);
		return 2;
	}
	memset(&sa, 0, sizeof(sa));
	sa.sa_handler = on_signal;
	sigaction(SIGINT, &sa, NULL);
	sigaction(SIGTERM, &sa, NULL);
	sigaction(SIGHUP, &sa, NULL);
	if (strcmp(mode, "--watch") == 0 || strcmp(mode, "--boot") == 0 ||
	    strcmp(mode, "--demo") == 0 || strcmp(mode, "--test") == 0)
		return run_watch(mode);
	if (strcmp(mode, "--info") != 0) {
		master_fd = open("/dev/dri/card0", O_RDWR | O_CLOEXEC);
		if (master_fd < 0 ||
		    drm_ioctl(master_fd, DRM_IOCTL_SET_MASTER, NULL) < 0) {
			fprintf(stderr, "display: another client owns DRM; not drawing\n");
			if (master_fd >= 0)
				close(master_fd);
			return 1;
		}
	}
	if (open_framebuffer(&fb) < 0) {
		fprintf(stderr, "%s: cannot open /dev/fb0: %s\n", argv[0],
			strerror(errno));
		if (master_fd >= 0)
			close(master_fd);
		return 1;
	}
	if (strcmp(mode, "--info") == 0) {
		print_info(&fb);
		close_framebuffer(&fb);
		return 0;
	}
	rc = run_shutdown(&fb);
	close_framebuffer(&fb);
	if (master_fd >= 0) {
		drm_ioctl(master_fd, DRM_IOCTL_DROP_MASTER, NULL);
		close(master_fd);
	}
	return rc;
}
