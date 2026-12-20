#define _GNU_SOURCE
#define ioctl fake_ioctl
#define mmap fake_mmap
#define munmap fake_munmap
#define glob fake_glob
#define globfree fake_globfree
#define main splash_program_main
#include "../tools/system/a7s-boot-splash.c"
#undef main
#undef ioctl
#undef mmap
#undef munmap
#undef glob
#undef globfree

#include <assert.h>
#include <stdarg.h>

static bool foreign_master;
static bool fail_modeset;
static bool fail_enable_once;
static bool connected = true;
static unsigned int modesets;
static unsigned int creates;
static unsigned int destroys;
static uint32_t scanned;
static uint32_t next_handle = 20;
static unsigned int fake_fbs;
static unsigned int probe_requests;
static struct drm_mode_modeinfo fake_mode = {
	.hdisplay = 640, .vdisplay = 480,
	.htotal = 800, .vtotal = 525, .clock = 25175,
	.type = DRM_MODE_TYPE_PREFERRED, .name = "640x480"
};

int fake_glob(const char *pattern, int flags,
	      int (*onerror)(const char *, int), glob_t *result)
{
	(void)pattern;
	(void)flags;
	(void)onerror;
	memset(result, 0, sizeof(*result));
	return GLOB_NOMATCH;
}

void fake_globfree(glob_t *result)
{
	(void)result;
}

int fake_ioctl(int fd, unsigned long request, ...)
{
	va_list ap;
	void *arg;
	(void)fd;
	va_start(ap, request);
	arg = va_arg(ap, void *);
	va_end(ap);
	if (request == DRM_IOCTL_SET_MASTER) {
		if (foreign_master) {
			errno = EBUSY;
			return -1;
		}
		return 0;
	}
	if (request == DRM_IOCTL_DROP_MASTER)
		return 0;
	if (request == DRM_IOCTL_MODE_GETRESOURCES) {
		struct drm_mode_card_res *res = arg;
		unsigned int i;
		/* Mirror drm_mode_getresources: a nonzero capacity requests a
		 * copy, and an unset destination fails with EFAULT. */
		if (res->count_fbs) {
			if (!res->fb_id_ptr) {
				errno = EFAULT;
				return -1;
			}
			for (i = 0; i < fake_fbs && i < res->count_fbs; i++)
				((uint32_t *)(uintptr_t)res->fb_id_ptr)[i] = 158 + i;
		}
		res->count_fbs = fake_fbs;
		if (res->count_crtcs) {
			if (!res->crtc_id_ptr) {
				errno = EFAULT;
				return -1;
			}
			((uint32_t *)(uintptr_t)res->crtc_id_ptr)[0] = 100;
			if (res->count_crtcs > 1)
				((uint32_t *)(uintptr_t)res->crtc_id_ptr)[1] = 200;
		}
		res->count_crtcs = 2;
		if (res->count_encoders) {
			if (!res->encoder_id_ptr) {
				errno = EFAULT;
				return -1;
			}
			((uint32_t *)(uintptr_t)res->encoder_id_ptr)[0] = 99;
		}
		res->count_encoders = 1;
		if (res->count_connectors) {
			if (!res->connector_id_ptr) {
				errno = EFAULT;
				return -1;
			}
			((uint32_t *)(uintptr_t)res->connector_id_ptr)[0] = 147;
		}
		res->count_connectors = 1;
		return 0;
	}
	if (request == DRM_IOCTL_MODE_GETCONNECTOR) {
		struct drm_mode_get_connector *conn = arg;
		unsigned int mode_count = connected ? 2 : 0;
		/* Mirror drm_mode_getconnector: counts at entry are copy
		 * capacities, and a nonzero count with a NULL destination
		 * fails with EFAULT.  count_modes == 0 is a probe request. */
		if (conn->count_encoders) {
			if (!conn->encoders_ptr) {
				errno = EFAULT;
				return -1;
			}
			((uint32_t *)(uintptr_t)conn->encoders_ptr)[0] = 99;
		}
		conn->count_encoders = 1;
		if (conn->count_modes == 0)
			probe_requests++;
		if (conn->count_modes >= mode_count && mode_count) {
			struct drm_mode_modeinfo *modes;
			if (!conn->modes_ptr) {
				errno = EFAULT;
				return -1;
			}
			modes = (void *)(uintptr_t)conn->modes_ptr;
			modes[0] = fake_mode;
			modes[0].hdisplay = 1920;
			modes[0].type = 0;
			modes[1] = fake_mode;
		}
		conn->connection = connected ? DRM_MODE_CONNECTED : 2;
		conn->connector_type = 10;
		conn->count_modes = mode_count;
		if (conn->count_props && !conn->props_ptr) {
			errno = EFAULT;
			return -1;
		}
		conn->count_props = 5;
		return 0;
	}
	if (request == DRM_IOCTL_MODE_GETENCODER) {
		struct drm_mode_get_encoder *enc = arg;
		enc->possible_crtcs = 2;
		enc->crtc_id = 0;
		return 0;
	}
	if (request == DRM_IOCTL_MODE_GETCRTC) {
		struct drm_mode_crtc *crtc = arg;
		crtc->fb_id = scanned;
		crtc->mode_valid = scanned != 0;
		crtc->mode = fake_mode;
		return 0;
	}
	if (request == DRM_IOCTL_MODE_CREATE_DUMB) {
		struct drm_mode_create_dumb *create = arg;
		creates++;
		create->handle = next_handle++;
		create->pitch = create->width * 4;
		create->size = (uint64_t)create->pitch * create->height;
		return 0;
	}
	if (request == DRM_IOCTL_MODE_ADDFB) {
		struct drm_mode_fb_cmd *fb = arg;
		fb->fb_id = fb->handle + 100;
		fake_fbs++;
		return 0;
	}
	if (request == DRM_IOCTL_MODE_MAP_DUMB) {
		struct drm_mode_map_dumb *map = arg;
		map->offset = 4096;
		return 0;
	}
	if (request == DRM_IOCTL_MODE_SETCRTC) {
		struct drm_mode_crtc *crtc = arg;
		modesets++;
		if (fail_modeset) {
			errno = EIO;
			return -1;
		}
		if (crtc->mode_valid && fail_enable_once) {
			fail_enable_once = false;
			errno = EIO;
			return -1;
		}
		scanned = crtc->mode_valid ? crtc->fb_id : 0;
		return 0;
	}
	if (request == DRM_IOCTL_MODE_RMFB) {
		if (*(uint32_t *)arg == scanned)
			scanned = 0;
		if (fake_fbs)
			fake_fbs--;
		return 0;
	}
	if (request == DRM_IOCTL_MODE_DESTROY_DUMB) {
		destroys++;
		return 0;
	}
	errno = EINVAL;
	return -1;
}

void *fake_mmap(void *address, size_t length, int protection, int flags, int fd,
		off_t offset)
{
	(void)address;
	(void)protection;
	(void)flags;
	(void)fd;
	(void)offset;
	return calloc(1, length);
}

int fake_munmap(void *address, size_t length)
{
	(void)length;
	free(address);
	return 0;
}

static void test_boot_states(void)
{
	assert(boot_state_from(0, 0, 34.0) == BOOT_STARTING);
	assert(boot_state_from(0, 0, 35.0) == BOOT_TIMEOUT);
	assert(boot_state_from(-1, 0, 36.0) == BOOT_TIMEOUT);
	assert(boot_state_from(1, 0, 100.0) == BOOT_STARTED);
	assert(boot_state_from(1, 1, 100.0) == BOOT_DEGRADED);
	assert(strcmp(boot_state_label(BOOT_TIMEOUT), "STARTUP TIMEOUT") == 0);
}

static void test_display_lifecycle(void)
{
	struct display_monitor monitor = {0};
	struct display_buffer buffer = {.fd = -1};
	struct output_snapshot out;
	struct system_status status = {
		.boot = BOOT_STARTED, .medium = "EMMC", .ssh = 0
	};
	unsigned int before;
	uint8_t *saved;

	assert(query_output(3, &out, true) == 0);
	assert(out.connected && out.crtc_id == 200);
	assert(out.mode.hdisplay == 640);
	update_display(&monitor, &buffer, 3, &out, &status, 0.0, PRESENT_WATCH);
	assert(creates == 0 && modesets == 0);
	foreign_master = true;
	update_display(&monitor, &buffer, 3, &out, &status, 2.0, PRESENT_WATCH);
	assert(monitor.state == DISPLAY_BUSY);
	assert(creates == 0 && modesets == 0 && !buffer.canvas.pixels);
	foreign_master = false;
	update_display(&monitor, &buffer, 3, &out, &status, 3.0, PRESENT_WATCH);
	assert(monitor.state == DISPLAY_ACTIVE);
	assert(creates == 1 && modesets == 2 && scanned == buffer.framebuffer);
	before = modesets;
	update_display(&monitor, &buffer, 3, &out, &status, 4.0, PRESENT_WATCH);
	assert(modesets == before && creates == 1);
	saved = malloc(buffer.size);
	assert(saved);
	memcpy(saved, buffer.canvas.pixels, buffer.size);
	foreign_master = true;
	status.ssh = 1;
	strcpy(status.address, "10.0.0.10");
	update_display(&monitor, &buffer, 3, &out, &status, 5.0, PRESENT_WATCH);
	assert(memcmp(saved, buffer.canvas.pixels, buffer.size) == 0);
	assert(modesets == before);
	foreign_master = false;
	update_display(&monitor, &buffer, 3, &out, &status, 6.0, PRESENT_WATCH);
	assert(modesets == before);
	assert(memcmp(saved, buffer.canvas.pixels, buffer.size) != 0);
	free(saved);

	fake_mode.hdisplay = 800;
	strcpy(fake_mode.name, "800x480");
	assert(query_output(3, &out, true) == 0);
	update_display(&monitor, &buffer, 3, &out, &status, 7.0, PRESENT_WATCH);
	assert(modesets == before);
	update_display(&monitor, &buffer, 3, &out, &status, 8.5, PRESENT_WATCH);
	assert(creates == 2 && modesets == before + 2);
	assert(buffer.canvas.w == 800);
	destroy_display_buffer(&buffer);
	assert(destroys == 2);
}

static void test_bounded_retries(void)
{
	struct display_monitor monitor = {0};
	struct display_buffer buffer = {.fd = -1};
	struct output_snapshot out;
	struct system_status status = {.boot = BOOT_STARTED};
	unsigned int count = creates;
	unsigned int i;

	fail_modeset = true;
	assert(query_output(3, &out, true) == 0);
	update_display(&monitor, &buffer, 3, &out, &status, 0.0, PRESENT_WATCH);
	for (i = 0; i < 15; i++)
		update_display(&monitor, &buffer, 3, &out, &status,
			       2.0 + i * 3.0, PRESENT_WATCH);
	assert(creates == count + 5);
	assert(monitor.state == DISPLAY_FAILED);
	connected = false;
	assert(query_output(3, &out, true) == 0);
	update_display(&monitor, &buffer, 3, &out, &status, 60.0, PRESENT_WATCH);
	assert(monitor.state == DISPLAY_DISCONNECTED && monitor.attempts == 0);
	fail_modeset = false;
	connected = true;
	assert(query_output(3, &out, true) == 0);
	update_display(&monitor, &buffer, 3, &out, &status, 61.0, PRESENT_WATCH);
	update_display(&monitor, &buffer, 3, &out, &status, 63.0, PRESENT_WATCH);
	assert(monitor.state == DISPLAY_ACTIVE && buffer.framebuffer);
	destroy_display_buffer(&buffer);
}

static void test_modeset_rollback(void)
{
	struct display_buffer buffer = {.fd = -1};
	struct output_snapshot out;
	struct system_status status = {.boot = BOOT_STARTED};
	uint32_t previous;

	assert(query_output(3, &out, true) == 0);
	assert(activate_display(&buffer, 3, &out, &status) == 0);
	previous = buffer.framebuffer;
	fail_enable_once = true;
	assert(activate_display(&buffer, 3, &out, &status) < 0);
	assert(buffer.framebuffer == previous && scanned == previous);
	destroy_display_buffer(&buffer);
}

static void test_lost_scanout_recovers(void)
{
	struct display_monitor monitor = {0};
	struct display_buffer buffer = {.fd = -1};
	struct output_snapshot out;
	struct system_status status = {.boot = BOOT_STARTED};
	unsigned int before;

	connected = true;
	foreign_master = false;
	fail_modeset = false;
	scanned = 0;
	fake_mode = (struct drm_mode_modeinfo) {
		.hdisplay = 640, .vdisplay = 480,
		.htotal = 800, .vtotal = 525, .clock = 25175,
		.type = DRM_MODE_TYPE_PREFERRED, .name = "640x480"
	};
	assert(query_output(3, &out, true) == 0);
	update_display(&monitor, &buffer, 3, &out, &status, 0.0, PRESENT_WATCH);
	update_display(&monitor, &buffer, 3, &out, &status, 2.0, PRESENT_WATCH);
	assert(monitor.state == DISPLAY_ACTIVE && buffer.framebuffer);
	before = modesets;

	scanned = 0;
	foreign_master = true;
	update_display(&monitor, &buffer, 3, &out, &status, 3.0, PRESENT_WATCH);
	assert(monitor.state == DISPLAY_BUSY);
	assert(modesets == before);

	foreign_master = false;
	update_display(&monitor, &buffer, 3, &out, &status, 4.0, PRESENT_WATCH);
	assert(monitor.state == DISPLAY_ACTIVE);
	assert(modesets == before + 2);
	assert(scanned == buffer.framebuffer);
	destroy_display_buffer(&buffer);
}

static void test_probe_and_cached_poll(void)
{
	struct output_snapshot out;
	unsigned int before;

	connected = true;
	foreign_master = false;
	before = probe_requests;
	assert(poll_output(3, &out, true) == 0);
	assert(out.connected && out.crtc_id == 200);
	assert(probe_requests == before + 1);
	before = probe_requests;
	assert(poll_output(3, &out, false) == 0);
	assert(out.connected);
	assert(probe_requests == before);
	foreign_master = true;
	assert(poll_output(3, &out, true) == 0);
	assert(out.connected);
	assert(probe_requests == before);
	foreign_master = false;
	connected = false;
	assert(poll_output(3, &out, true) == 0);
	assert(!out.connected);
	connected = true;
}

int main(void)
{
	test_boot_states();
	test_display_lifecycle();
	test_bounded_retries();
	test_modeset_rollback();
	test_lost_scanout_recovers();
	test_probe_and_cached_poll();
	puts("display lifecycle, ownership, status, retries and scan loss: PASS");
	return 0;
}
