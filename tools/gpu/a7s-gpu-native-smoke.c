/* SPDX-License-Identifier: MIT */
/* Native EGL/GLES2 correctness test, not a fill-rate or desktop benchmark. */
#define _XOPEN_SOURCE 700
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES2/gl2.h>
#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <getopt.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

static const unsigned char colors[][4] = {
    {255, 0, 0, 255}, {0, 255, 0, 255},
    {0, 0, 255, 255}, {255, 255, 255, 255}
};

static int contains_case(const char *text, const char *word)
{
    size_t n = strlen(word);
    for (; *text; text++) {
        size_t i = 0;
        while (i < n && text[i] &&
               tolower((unsigned char)text[i]) == tolower((unsigned char)word[i]))
            i++;
        if (i == n)
            return 1;
    }
    return 0;
}

static int hardware_renderer(const char *vendor, const char *renderer)
{
    const char *software[] = {"llvmpipe", "softpipe", "swrast", "lavapipe", "software"};
    for (size_t i = 0; i < sizeof(software) / sizeof(software[0]); i++)
        if (contains_case(vendor, software[i]) || contains_case(renderer, software[i]))
            return 0;
    return contains_case(renderer, "PowerVR") || contains_case(renderer, "BXM");
}

static int pixels_match(const unsigned char *data, size_t size, const unsigned char rgba[4])
{
    if (!size || size % 4)
        return 0;
    for (size_t i = 0; i < size; i++)
        if (abs((int)data[i] - rgba[i % 4]) > 1)
            return 0;
    return 1;
}

static int pvr_node(const char *node)
{
    const char *start = "/dev/dri/renderD";
    char path[PATH_MAX], driver[PATH_MAX];
    size_t n = strlen(start);
    if (strncmp(node, start, n) || !node[n] || strlen(node) > 63)
        return 0;
    for (const char *p = node + n; *p; p++)
        if (!isdigit((unsigned char)*p))
            return 0;
    snprintf(path, sizeof(path), "/sys/class/drm/%.63s/device/driver", node + 9);
    return realpath(path, driver) && contains_case(driver, "pvr");
}

static int has_open_pvr_node(void)
{
    DIR *directory = opendir("/proc/self/fd");
    struct dirent *entry;
    int found = 0;
    if (!directory)
        return 0;
    while ((entry = readdir(directory))) {
        char path[1024], target[PATH_MAX];
        snprintf(path, sizeof(path), "/proc/self/fd/%s", entry->d_name);
        ssize_t n = readlink(path, target, sizeof(target) - 1);
        if (n < 0)
            continue;
        target[n] = 0;
        if (pvr_node(target)) {
            printf("DRM open=%s\n", target);
            found = 1;
        }
    }
    closedir(directory);
    return found;
}

static int extension(const char *extensions, const char *name)
{
    const char *p = extensions;
    size_t n = strlen(name);
    if (!p)
        return 0;
    while ((p = strstr(p, name))) {
        if ((p == extensions || p[-1] == ' ') && (!p[n] || p[n] == ' '))
            return 1;
        p += n;
    }
    return 0;
}

static EGLDisplay choose_display(void)
{
    const char *extensions = eglQueryString(EGL_NO_DISPLAY, EGL_EXTENSIONS);
    PFNEGLGETPLATFORMDISPLAYEXTPROC platform =
        (PFNEGLGETPLATFORMDISPLAYEXTPROC)eglGetProcAddress("eglGetPlatformDisplayEXT");
    if (!platform) {
        fprintf(stderr, "FAIL: eglGetPlatformDisplayEXT is unavailable\n");
        return EGL_NO_DISPLAY;
    }
    if (extension(extensions, "EGL_EXT_device_enumeration") &&
        extension(extensions, "EGL_EXT_device_query") &&
        extension(extensions, "EGL_EXT_platform_device")) {
        PFNEGLQUERYDEVICESEXTPROC query =
            (PFNEGLQUERYDEVICESEXTPROC)eglGetProcAddress("eglQueryDevicesEXT");
        PFNEGLQUERYDEVICESTRINGEXTPROC string =
            (PFNEGLQUERYDEVICESTRINGEXTPROC)eglGetProcAddress("eglQueryDeviceStringEXT");
        EGLDeviceEXT devices[64];
        EGLint count = 0;
        if (!query || !string || !query(64, devices, &count)) {
            fprintf(stderr, "FAIL: EGL device enumeration failed\n");
            return EGL_NO_DISPLAY;
        }
        for (int i = 0; i < count && i < 64; i++) {
            if (!extension(string(devices[i], EGL_EXTENSIONS), "EGL_EXT_device_drm_render_node"))
                continue;
            const char *node = string(devices[i], EGL_DRM_RENDER_NODE_FILE_EXT);
            if (node && pvr_node(node)) {
                printf("EGL platform=device DRM=%s\n", node);
                return platform(EGL_PLATFORM_DEVICE_EXT, devices[i], NULL);
            }
        }
        fprintf(stderr, "FAIL: EGL enumeration found no PVR-bound render node\n");
        return EGL_NO_DISPLAY;
    }
    if (!extension(extensions, "EGL_MESA_platform_surfaceless")) {
        fprintf(stderr, "FAIL: no device or surfaceless EGL platform\n");
        return EGL_NO_DISPLAY;
    }
    puts("EGL platform=surfaceless; checking PVR binding after context creation");
    return platform(EGL_PLATFORM_SURFACELESS_MESA, EGL_DEFAULT_DISPLAY, NULL);
}

static GLuint shader(GLenum type, const char *source)
{
    GLuint result = glCreateShader(type);
    GLint status = GL_FALSE;
    glShaderSource(result, 1, &source, NULL);
    glCompileShader(result);
    glGetShaderiv(result, GL_COMPILE_STATUS, &status);
    if (!status) {
        char log[2048] = {0};
        glGetShaderInfoLog(result, sizeof(log), NULL, log);
        fprintf(stderr, "FAIL: shader compile: %s\n", log);
        glDeleteShader(result);
        return 0;
    }
    return result;
}

static double seconds_now(void)
{
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now)) {
        perror("clock_gettime");
        exit(1);
    }
    return now.tv_sec + now.tv_nsec / 1000000000.0;
}

static void print_mappings(void)
{
    char line[8192], previous[8192] = {0};
    FILE *file = fopen("/proc/self/maps", "r");
    if (!file)
        return;
    while (fgets(line, sizeof(line), file)) {
        char *path = strchr(line, '/');
        if (path && (strstr(path, "/libEGL") || strstr(path, "/libGLES") ||
                     strstr(path, "/libgbm") || strstr(path, "/pvr_dri.so")) &&
            strcmp(previous, path)) {
            printf("GPU map=%s", path);
            snprintf(previous, sizeof(previous), "%s", path);
        }
    }
    fclose(file);
}

static int run(unsigned width, unsigned height, unsigned seconds)
{
    const EGLint config_attributes[] = {
        EGL_SURFACE_TYPE, EGL_PBUFFER_BIT, EGL_RENDERABLE_TYPE, EGL_OPENGL_ES2_BIT,
        EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8, EGL_ALPHA_SIZE, 8,
        EGL_DEPTH_SIZE, 0, EGL_NONE
    };
    const EGLint surface_attributes[] = {EGL_WIDTH, width, EGL_HEIGHT, height, EGL_NONE};
    const EGLint context_attributes[] = {EGL_CONTEXT_CLIENT_VERSION, 2, EGL_NONE};
    EGLDisplay display = choose_display();
    EGLContext context = EGL_NO_CONTEXT;
    EGLSurface surface = EGL_NO_SURFACE;
    EGLConfig config;
    EGLint count = 0, major, minor;
    GLuint shaders[2] = {0}, program = 0;
    unsigned char *data = NULL;
    size_t bytes = (size_t)width * height * 4;
    unsigned long frames = 0;
    double start = 0, elapsed = 0, last_report = 0;
    int initialized = 0, status = 1;

#define EGL_CHECK(call) do { if (!(call)) { \
    fprintf(stderr, "FAIL: %s EGL error=0x%04x\n", #call, eglGetError()); \
    goto cleanup; } } while (0)
    EGL_CHECK(display != EGL_NO_DISPLAY);
    EGL_CHECK(eglInitialize(display, &major, &minor));
    initialized = 1;
    printf("EGL version=%d.%d vendor=%s\n", major, minor, eglQueryString(display, EGL_VENDOR));
    EGL_CHECK(eglBindAPI(EGL_OPENGL_ES_API));
    EGL_CHECK(eglChooseConfig(display, config_attributes, &config, 1, &count));
    EGL_CHECK(count == 1);
    surface = eglCreatePbufferSurface(display, config, surface_attributes);
    EGL_CHECK(surface != EGL_NO_SURFACE);
    context = eglCreateContext(display, config, EGL_NO_CONTEXT, context_attributes);
    EGL_CHECK(context != EGL_NO_CONTEXT);
    EGL_CHECK(eglMakeCurrent(display, surface, surface, context));
    const char *vendor = (const char *)glGetString(GL_VENDOR);
    const char *renderer = (const char *)glGetString(GL_RENDERER);
    const char *version = (const char *)glGetString(GL_VERSION);
    if (!vendor || !renderer || !version || !hardware_renderer(vendor, renderer)) {
        fprintf(stderr, "FAIL: missing or non-PowerVR/software renderer\n");
        goto cleanup;
    }
    printf("GL vendor=%s\nGL renderer=%s\nGL version=%s\n", vendor, renderer, version);
    if (!has_open_pvr_node()) {
        fprintf(stderr, "FAIL: context has no open PVR-bound render node\n");
        goto cleanup;
    }
    print_mappings();
    shaders[0] = shader(GL_VERTEX_SHADER,
        "attribute vec2 pos; void main(){gl_Position=vec4(pos,0.,1.);}");
    shaders[1] = shader(GL_FRAGMENT_SHADER,
        "precision mediump float; uniform vec4 color; void main(){gl_FragColor=color;}");
    if (!shaders[0] || !shaders[1])
        goto cleanup;
    program = glCreateProgram();
    glAttachShader(program, shaders[0]);
    glAttachShader(program, shaders[1]);
    glBindAttribLocation(program, 0, "pos");
    glLinkProgram(program);
    GLint linked = GL_FALSE;
    glGetProgramiv(program, GL_LINK_STATUS, &linked);
    if (!linked) {
        char log[2048] = {0};
        glGetProgramInfoLog(program, sizeof(log), NULL, log);
        fprintf(stderr, "FAIL: program link: %s\n", log);
        goto cleanup;
    }
    glUseProgram(program);
    GLint uniform = glGetUniformLocation(program, "color");
    if (uniform < 0) {
        fprintf(stderr, "FAIL: color uniform missing\n");
        goto cleanup;
    }
    const GLfloat vertices[] = {-1, -1, 3, -1, -1, 3};
    glVertexAttribPointer(0, 2, GL_FLOAT, GL_FALSE, 0, vertices);
    glEnableVertexAttribArray(0);
    glViewport(0, 0, width, height);
    glDisable(GL_DITHER);
    data = malloc(bytes);
    if (!data) {
        fprintf(stderr, "FAIL: pixel-buffer allocation\n");
        goto cleanup;
    }
    start = last_report = seconds_now();
    do {
        const unsigned char *rgba = colors[frames % 4];
        glUniform4f(uniform, rgba[0] / 255.0f, rgba[1] / 255.0f,
                    rgba[2] / 255.0f, rgba[3] / 255.0f);
        glDrawArrays(GL_TRIANGLES, 0, 3);
        glFinish();
        glReadPixels(0, 0, width, height, GL_RGBA, GL_UNSIGNED_BYTE, data);
        GLenum error = glGetError();
        if (error != GL_NO_ERROR || !pixels_match(data, bytes, rgba)) {
            fprintf(stderr, "FAIL: frame=%lu GLES error=0x%04x or pixel mismatch\n", frames, error);
            goto cleanup;
        }
        frames++;
        double now = seconds_now();
        elapsed = now - start;
        if (now - last_report >= 5) {
            printf("progress frames=%lu elapsed=%.1fs pixels=PASS\n", frames, elapsed);
            last_report = now;
        }
    } while (frames < 4 || elapsed < seconds);
    status = 0;

cleanup:
    free(data);
    if (program)
        glDeleteProgram(program);
    for (size_t i = 0; i < 2; i++)
        if (shaders[i])
            glDeleteShader(shaders[i]);
    if (initialized) {
        if (!eglMakeCurrent(display, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT))
            status = 1;
        if (context != EGL_NO_CONTEXT && !eglDestroyContext(display, context))
            status = 1;
        if (surface != EGL_NO_SURFACE && !eglDestroySurface(display, surface))
            status = 1;
        if (!eglTerminate(display))
            status = 1;
    }
    if (!status)
        printf("PASS hardware=PowerVR shader=PASS pixels=PASS surface=%ux%u frames=%lu "
               "elapsed=%.3fs correctness-only\n", width, height, frames, elapsed);
    else
        fprintf(stderr, "FAIL: native GPU test or EGL teardown failed\n");
    return status;
#undef EGL_CHECK
}

static unsigned number(const char *text, unsigned min, unsigned max)
{
    char *end;
    errno = 0;
    unsigned long value = strtoul(text, &end, 10);
    if (errno || end == text || *end || value < min || value > max) {
        fprintf(stderr, "invalid integer '%s': expected %u..%u\n", text, min, max);
        exit(2);
    }
    return value;
}

int main(int argc, char **argv)
{
    unsigned width = 16, height = 16, seconds = 0;
    const struct option options[] = {
        {"width", required_argument, NULL, 1}, {"height", required_argument, NULL, 2},
        {"seconds", required_argument, NULL, 3}, {"help", no_argument, NULL, 4},
        {"self-test", no_argument, NULL, 5}, {NULL, 0, NULL, 0}
    };
    int option;
    setvbuf(stdout, NULL, _IOLBF, 0);
    while ((option = getopt_long(argc, argv, "", options, NULL)) != -1) {
        switch (option) {
        case 1: width = number(optarg, 1, 4096); break;
        case 2: height = number(optarg, 1, 4096); break;
        case 3: seconds = number(optarg, 0, 3600); break;
        case 4:
            puts("Native offscreen EGL/GLES2 correctness test; not a performance benchmark.\n"
                 "Options: --width 1..4096 --height 1..4096 --seconds 0..3600 --self-test\n"
                 "Default 16x16, four color frames. Run via a7s-gpu-run --backend surfaceless.\n"
                 "An external timeout is required for wedged driver calls. No display scanout.");
            return 0;
        case 5:
            if (!pixels_match(colors[0], 4, colors[0]) ||
                pixels_match(colors[1], 4, colors[0]) || pixels_match(colors[0], 0, colors[0]) ||
                !hardware_renderer("Imagination", "PowerVR B-Series BXM-4-64") ||
                hardware_renderer("Mesa", "llvmpipe") ||
                hardware_renderer("Software", "PowerVR BXM") || hardware_renderer("Vendor", "unknown"))
                return 1;
            puts("SELF-TEST PASS: C pixel verification and hardware-renderer rejection");
            return 0;
        default: return 2;
        }
    }
    if (optind != argc) {
        fprintf(stderr, "unexpected positional argument\n");
        return 2;
    }
    return run(width, height, seconds);
}
