// SPDX-License-Identifier: GPL-2.0-only
/* Check pixels offscreen or opt in to a live DSI demonstration. */
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES3/gl3.h>
#include <drm_fourcc.h>
#include <gbm.h>

int panel_size(int fd, int *width, int *height);
int show_scene(int fd, EGLDisplay, EGLSurface, struct gbm_surface *,
               GLuint (*shader)(GLenum, const char *), unsigned, unsigned, int);

#define CHECK(test) do { if (!(test)) { \
	printf("failed=%s egl=0x%x gl=0x%x\n", #test, eglGetError(), glGetError()); \
	exit(1); \
} } while (0)

static GLuint shader(GLenum type, const char *src)
{
	GLuint id = glCreateShader(type);
	GLint ok;

	glShaderSource(id, 1, &src, NULL);
	glCompileShader(id);
	glGetShaderiv(id, GL_COMPILE_STATUS, &ok);
	if (!ok) {
		char log[512];
		glGetShaderInfoLog(id, sizeof(log), NULL, log);
		fprintf(stderr, "shader=%s\n", log);
	}
	CHECK(ok);
	return id;
}

/* A CPU read before submission and a GPU copy must both preserve every byte. */
static void check_buffers(void)
{
	enum { COUNT = 32, SIZE = 4096, ROUNDS = 64 };
	GLuint buffers[COUNT], copy;
	unsigned bad_cpu = 0, bad_gpu = 0;

	glGenBuffers(COUNT, buffers);
	glGenBuffers(1, &copy);
	glBindBuffer(GL_COPY_WRITE_BUFFER, copy);
	glBufferData(GL_COPY_WRITE_BUFFER, COUNT * SIZE, NULL, GL_STREAM_READ);
	for (int i = 0; i < COUNT; i++) {
		glBindBuffer(GL_COPY_READ_BUFFER, buffers[i]);
		glBufferData(GL_COPY_READ_BUFFER, SIZE, NULL, GL_DYNAMIC_DRAW);
	}
	for (int r = 0; r < ROUNDS; r++) {
		unsigned char pattern[SIZE];
		for (int i = 0; i < COUNT; i++) {
			glBindBuffer(GL_COPY_READ_BUFFER, buffers[i]);
			memset(pattern, r + i + 1, SIZE);
			glBufferSubData(GL_COPY_READ_BUFFER, 0, SIZE, pattern);
		}
		for (int i = COUNT - 1; i >= 0; i--) {
			glBindBuffer(GL_COPY_READ_BUFFER, buffers[i]);
			const void *p = glMapBufferRange(GL_COPY_READ_BUFFER, 0, SIZE, GL_MAP_READ_BIT);
			CHECK(p);
			memset(pattern, r + i + 1, SIZE);
			bad_cpu += memcmp(pattern, p, SIZE) != 0;
			CHECK(glUnmapBuffer(GL_COPY_READ_BUFFER));
		}
		for (int i = 0; i < COUNT; i++) {
			glBindBuffer(GL_COPY_READ_BUFFER, buffers[i]);
			glCopyBufferSubData(GL_COPY_READ_BUFFER, GL_COPY_WRITE_BUFFER, 0, i * SIZE, SIZE);
		}
		const unsigned char *p = glMapBufferRange(GL_COPY_WRITE_BUFFER, 0, COUNT * SIZE, GL_MAP_READ_BIT);
		CHECK(p);
		for (int i = 0; i < COUNT; i++) {
			memset(pattern, r + i + 1, SIZE);
			bad_gpu += memcmp(pattern, p + i * SIZE, SIZE) != 0;
		}
		CHECK(glUnmapBuffer(GL_COPY_WRITE_BUFFER));
		CHECK(glGetError() == GL_NO_ERROR);
	}
	glDeleteBuffers(1, &copy);
	glDeleteBuffers(COUNT, buffers);
	printf("buffers=%u size=%u cpu_mismatch=%u copy_mismatch=%u\n",
	       COUNT * ROUNDS, SIZE, bad_cpu, bad_gpu);
	CHECK(!bad_cpu && !bad_gpu);
}

static void check_clear(void)
{
	GLubyte pixels[64 * 64 * 4];
	unsigned wrong = 0;

	glClearColor(1, 0, 0, 1);
	glClear(GL_COLOR_BUFFER_BIT);
	glEnable(GL_SCISSOR_TEST);
	glScissor(19, 7, 11, 42);
	glClearColor(0, 1, 0, 1);
	glClear(GL_COLOR_BUFFER_BIT);
	glDisable(GL_SCISSOR_TEST);
	glReadPixels(0, 0, 64, 64, GL_RGBA, GL_UNSIGNED_BYTE, pixels);
	CHECK(glGetError() == GL_NO_ERROR);
	for (int y = 0; y < 64; y++)
		for (int x = 0; x < 64; x++) {
			int inside = x >= 19 && x < 30 && y >= 7 && y < 49;
			GLubyte *p = &pixels[4 * (y * 64 + x)];
			wrong += p[0] != (inside ? 0 : 255) ||
				 p[1] != (inside ? 255 : 0) || p[2] != 0;
		}
	printf("scissor_pixels=4096 wrong=%u\n", wrong);
	CHECK(!wrong);
}

static void draw(int stencil)
{
	static const GLfloat vertices[] = { -0.8f, -0.8f, 0.8f, -0.8f, 0.0f, 0.8f };
	GLubyte edge[4] = {0}, center[4] = {0};
	GLint linked;
	GLuint program;

	glViewport(0, 0, 64, 64);
	puts("step=clear");
	glClearColor(1, 0, 0, 1);
	glClear(GL_COLOR_BUFFER_BIT);
	glFinish();
	CHECK(glGetError() == GL_NO_ERROR);
	if (stencil) {
		GLint bits;
		glGetIntegerv(GL_STENCIL_BITS, &bits);
		CHECK(bits >= 8);
		glClearStencil(0);
		glClear(GL_STENCIL_BUFFER_BIT);
		glEnable(GL_SCISSOR_TEST);
		glScissor(32, 0, 32, 64);
		glClearStencil(1);
		glClear(GL_STENCIL_BUFFER_BIT);
		glDisable(GL_SCISSOR_TEST);
		glEnable(GL_STENCIL_TEST);
		glStencilFunc(GL_EQUAL, 1, 0xff);
	}
	puts("step=draw");
	program = glCreateProgram();
	glAttachShader(program, shader(GL_VERTEX_SHADER,
		"attribute vec2 p; void main(){gl_Position=vec4(p,0.,1.);}"));
	glAttachShader(program, shader(GL_FRAGMENT_SHADER,
		"precision mediump float; void main(){gl_FragColor=vec4(0.,1.,0.,1.);}"));
	glBindAttribLocation(program, 0, "p");
	glLinkProgram(program);
	glGetProgramiv(program, GL_LINK_STATUS, &linked);
	CHECK(linked);
	glUseProgram(program);
	glVertexAttribPointer(0, 2, GL_FLOAT, GL_FALSE, 0, vertices);
	glEnableVertexAttribArray(0);
	glDrawArrays(GL_TRIANGLES, 0, 3);
	glFinish();
	CHECK(glGetError() == GL_NO_ERROR);
	puts("step=readback");
	glReadPixels(stencil ? 31 : 1, stencil ? 32 : 1, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, edge);
	glReadPixels(32, 32, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, center);
	CHECK(glGetError() == GL_NO_ERROR);
	printf("edge=%u,%u,%u center=%u,%u,%u\n", edge[0], edge[1], edge[2],
	       center[0], center[1], center[2]);
	CHECK(edge[0] == 255 && !edge[1] && !edge[2]);
	CHECK(!center[0] && center[1] == 255 && !center[2]);
}

int main(int argc, char **argv)
{
	int clear = argc == 3 && !strcmp(argv[2], "--scissor");
	int buffers = argc == 3 && !strcmp(argv[2], "--buffers");
	int stencil = argc == 4 && !strcmp(argv[2], "--stencil");
	const EGLint attrs[] = { EGL_RENDERABLE_TYPE, EGL_OPENGL_ES2_BIT,
		EGL_SURFACE_TYPE, EGL_WINDOW_BIT, EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8,
		EGL_BLUE_SIZE, 8, EGL_STENCIL_SIZE, stencil ? 8 : 0, EGL_NONE };
	const EGLint es[] = { EGL_CONTEXT_CLIENT_VERSION, buffers ? 3 : 2, EGL_NONE };
	EGLConfig list[128], config = NULL;
	EGLint count, visual, major, minor;
	EGLSurface surface = EGL_NO_SURFACE;
	struct gbm_surface *window = NULL;
	struct gbm_device *gbm;
	EGLDisplay display;
	EGLContext ctx;
	GLuint fb, tex;
	int fd, width = 64, height = 64, passed = 1;
	int live = argc == 3 && !strcmp(argv[2], "--show");

	setbuf(stdout, NULL);
	int timed = argc == 5 && !strcmp(argv[2], "--sync");
	if (timed && ((strcmp(argv[3], "implicit") && strcmp(argv[3], "explicit")) ||
		      (strcmp(argv[4], "light") && strcmp(argv[4], "heavy"))))
		return 2;
	live |= timed;
	if (stencil && strcmp(argv[3], "linear") && strcmp(argv[3], "block"))
		return 2;
	if (!live && !clear && !buffers && !stencil && argc != 2)
		return 2;
	fd = open(argv[1], O_RDWR | O_CLOEXEC);
	CHECK(fd >= 0);
	printf("device=%s\n", argv[1]);
	if (live)
		CHECK(panel_size(fd, &width, &height));
	gbm = gbm_create_device(fd);
	CHECK(gbm);
	display = eglGetPlatformDisplay(EGL_PLATFORM_GBM_KHR, gbm, NULL);
	CHECK(eglInitialize(display, &major, &minor));
	printf("egl=%d.%d\n", major, minor);
	CHECK(eglChooseConfig(display, attrs, list, 128, &count));
	for (int i = 0; i < count; i++) {
		CHECK(eglGetConfigAttrib(display, list[i], EGL_NATIVE_VISUAL_ID, &visual));
		if (visual == GBM_FORMAT_XRGB8888) {
			config = list[i];
			break;
		}
	}
	CHECK(config);
	ctx = eglCreateContext(display, config, EGL_NO_CONTEXT, es);
	CHECK(ctx != EGL_NO_CONTEXT);
	if (!buffers && !strncmp(argv[1], "/dev/dri/card", 13)) {
		uint32_t usage = GBM_BO_USE_SCANOUT | GBM_BO_USE_RENDERING;
		if (stencil) {
			uint64_t mod = !strcmp(argv[3], "linear") ? DRM_FORMAT_MOD_LINEAR :
				DRM_FORMAT_MOD_NVIDIA_16BX2_BLOCK(2);
			window = gbm_surface_create_with_modifiers2(gbm, width, height,
				GBM_FORMAT_XRGB8888, &mod, 1, usage);
		} else {
			window = gbm_surface_create(gbm, width, height, GBM_FORMAT_XRGB8888, usage);
		}
		CHECK(window);
		surface = eglCreatePlatformWindowSurface(display, config, window, NULL);
		CHECK(surface != EGL_NO_SURFACE);
	}
	CHECK(eglMakeCurrent(display, surface, surface, ctx));
	const char *renderer = (const char *)glGetString(GL_RENDERER);
	CHECK(renderer);
	printf("renderer=%s\nversion=%s\n", renderer, glGetString(GL_VERSION));
	CHECK(!strstr(renderer, "llvmpipe") && !strstr(renderer, "softpipe"));
	if (stencil)
		CHECK(window);
	if (!window && !buffers) {
		glGenTextures(1, &tex);
		glBindTexture(GL_TEXTURE_2D, tex);
		glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, 64, 64, 0, GL_RGBA, GL_UNSIGNED_BYTE, NULL);
		glGenFramebuffers(1, &fb);
		glBindFramebuffer(GL_FRAMEBUFFER, fb);
		glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, tex, 0);
		CHECK(glCheckFramebufferStatus(GL_FRAMEBUFFER) == GL_FRAMEBUFFER_COMPLETE);
	}
	if (live) {
		CHECK(window);
		passed = show_scene(fd, display, surface, window, shader, timed ? 240 : 0,
				    timed && !strcmp(argv[4], "heavy") ? 5 : 1,
				    timed && !strcmp(argv[3], "explicit"));
	} else {
		if (buffers)
			check_buffers();
		else if (clear)
			check_clear();
		else
			draw(stencil);
	}
	if (!live && window) {
		struct gbm_bo *bo;

		CHECK(eglSwapBuffers(display, surface));
		bo = gbm_surface_lock_front_buffer(window);
		CHECK(bo);
		printf("gbm_stride=%u modifier=%llx\n", gbm_bo_get_stride(bo),
		       (unsigned long long)gbm_bo_get_modifier(bo));
		gbm_surface_release_buffer(window, bo);
	}
	eglMakeCurrent(display, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT);
	if (window)
		eglDestroySurface(display, surface);
	eglDestroyContext(display, ctx);
	eglTerminate(display);
	if (window)
		gbm_surface_destroy(window);
	gbm_device_destroy(gbm);
	close(fd);
	if (!passed)
		return 1;
	puts("result=pass");
	return 0;
}
