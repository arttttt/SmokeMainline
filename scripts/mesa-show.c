// SPDX-License-Identifier: GPL-2.0-only
/* Animate a lit trefoil on the active DSI output. Keep the console FB alive. */
#include <errno.h>
#include <linux/dma-buf.h>
#include <linux/sync_file.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <math.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <drm_fourcc.h>
#include <xf86drm.h>
#include <xf86drmMode.h>
#include <gbm.h>
#include <EGL/egl.h>
#include <GLES2/gl2.h>

static volatile sig_atomic_t stopped;

struct flip_test {
	unsigned frames, passes, pending, overdue, waits;
	unsigned writer_pending, writer_late, checked;
	double max_wait;
	int explicit_wait, bar_x;
};

static struct flip_test test;

static void stop(int sig)
{
	stopped = 1;
}

static double now(void)
{
	struct timespec ts;

	clock_gettime(CLOCK_MONOTONIC, &ts);
	return ts.tv_sec + ts.tv_nsec * 1e-9;
}

/* Model space. The XY projection of the tangent never vanishes. */
struct vec { float x, y, z; };
struct vertex { struct vec p, n; float along; };
enum { RINGS = 192, SIDES = 24 };
static struct vertex mesh[(RINGS + 1) * SIDES];
static GLushort indices[RINGS * SIDES * 6];

static struct vec unit(struct vec a)
{
	float k = 1.f / sqrtf(a.x * a.x + a.y * a.y + a.z * a.z);

	return (struct vec){ k * a.x, k * a.y, k * a.z };
}

static void knot(void)
{
	int count = 0;

	for (int i = 0; i <= RINGS; i++) {
		float t = 2.f * M_PI * i / RINGS;
		struct vec p = { sinf(t) + 2*sinf(2*t), cosf(t) - 2*cosf(2*t),
				 -1.08f*sinf(3*t) };
		struct vec d = unit((struct vec){ cosf(t) + 4*cosf(2*t),
				 -sinf(t) + 4*sinf(2*t), -3.24f*cosf(3*t) });
		struct vec a = unit((struct vec){ -d.y, d.x, 0 });
		struct vec b = { -d.z*a.y, d.z*a.x, d.x*a.y - d.y*a.x };

		for (int j = 0; j < SIDES; j++) {
			float s = 2.f * M_PI * j / SIDES, x = cosf(s), y = sinf(s);
			struct vec n = { x*a.x + y*b.x, x*a.y + y*b.y, y*b.z };
			int k = i * SIDES + j, next = i * SIDES + (j + 1) % SIDES;

			mesh[k] = (struct vertex){
				{ p.x + .46f*n.x, p.y + .46f*n.y, p.z + .46f*n.z },
				n, (float)i / RINGS
			};
			if (i == RINGS)
				continue;
			indices[count++] = k;
			indices[count++] = next;
			indices[count++] = k + SIDES;
			indices[count++] = next;
			indices[count++] = next + SIDES;
			indices[count++] = k + SIDES;
		}
	}
}

static const char model_vs[] =
	"attribute vec3 p,n; attribute float u; uniform mediump float t;"
	"varying mediump vec3 N; varying mediump float U;"
	"mat2 spin(float a){float c=cos(a),s=sin(a);return mat2(c,s,-s,c);}"
	"vec3 turn(vec3 a){a.xz=spin(0.94*sin(t*.71))*a.xz;"
	"a.yz=spin(.44*cos(t*.81))*a.yz;a.xy=spin(t*.48)*a.xy;return a;}"
	"void main(){vec3 v=turn(p); N=turn(n); U=u;"
	"gl_Position=vec4(3.14*v.xy,-v.z,12.5-v.z);}";
static const char model_fs[] =
	"precision mediump float; varying vec3 N; varying float U; uniform mediump float t;"
	"void main(){vec3 n=normalize(N);"
	"float x=fract(U*3.-t*.26);float band=smoothstep(.72,.74,x)-smoothstep(.93,.95,x);"
	"vec3 base=mix(mix(vec3(.03,.37,.77),vec3(.04,.97,.77),.5+.5*n.y),"
	"vec3(1.,.36,.095),band);"
	"vec3 L=normalize(vec3(-.5,.8,.68));float key=max(0.,dot(n,L));"
	"float rim=pow(1.-clamp(n.z,0.,1.),3.);"
	"float gloss=pow(max(0.,dot(n,normalize(L+vec3(0.,0.,1.)))),40.);"
	"vec3 c=base*(.31+.78*key)+vec3(.35,.68,.95)*rim+vec3(.91,.97,1.)*gloss;"
	"gl_FragColor=vec4(c,1.);}";
static const char flat_vs[] =
	"attribute vec2 p; varying mediump vec2 uv;"
	"void main(){uv=p*.5+.5;gl_Position=vec4(p,0.,1.);}";
static const char flat_fs[] =
	"precision mediump float;varying vec2 uv;uniform sampler2D img;uniform vec3 ink;"
	"void main(){if(ink.x>=0.){gl_FragColor=vec4(ink,1.);return;}"
	"vec4 m=texture2D(img,uv);vec2 v=uv-.5;"
	"vec3 bg=vec3(.027,.047,.09)+vec3(.02,.105,.18)*max(0.,1.-dot(v,v)*4.);"
	"gl_FragColor=vec4(m.rgb+bg*(1.-m.a),1.);}";

static GLuint program(GLuint (*shader)(GLenum, const char *), const char *vs, const char *fs)
{
	GLuint id = glCreateProgram();
	GLint ok;

	glAttachShader(id, shader(GL_VERTEX_SHADER, vs));
	glAttachShader(id, shader(GL_FRAGMENT_SHADER, fs));
	glBindAttribLocation(id, 0, "p");
	glBindAttribLocation(id, 1, "n");
	glBindAttribLocation(id, 2, "u");
	glLinkProgram(id);
	glGetProgramiv(id, GL_LINK_STATUS, &ok);
	if (!ok) {
		char log[512];
		glGetProgramInfoLog(id, sizeof(log), NULL, log);
		fprintf(stderr, "link=%s\n", log);
		exit(1);
	}
	return id;
}

static const unsigned char glyph[91][5] = {
	['0']={62,81,73,69,62}, ['1']={0,66,127,64,0}, ['2']={98,81,73,73,70},
	['3']={34,65,73,73,54}, ['4']={24,20,18,127,16}, ['5']={47,73,73,73,49},
	['6']={62,73,73,73,50}, ['7']={1,113,9,5,3}, ['8']={54,73,73,73,54},
	['9']={38,73,73,73,62}, ['/']={64,48,8,6,1}, ['A']={126,9,9,9,126},
	['E']={127,73,73,73,65}, ['F']={127,9,9,9,1}, ['G']={62,65,73,73,58},
	['I']={0,65,127,65,0}, ['K']={127,8,20,34,65}, ['L']={127,64,64,64,64},
	['M']={127,2,12,2,127}, ['N']={127,2,12,16,127}, ['O']={62,65,65,65,62},
	['P']={127,9,9,9,6}, ['R']={127,9,25,41,70}, ['S']={38,73,73,73,50},
};

static void label(const char *s, float top, float size, int w, int h)
{
	GLfloat v[32*35*12];
	float left = (w - (strlen(s)*6-1)*size) * .5f;
	int count = 0;

	for (int i = 0; s[i] && i < 32; ++i) {
		for (int j = 0; j < 5; j++) {
			unsigned int bits = glyph[(unsigned char)s[i]][j];
			for (int k = 0; k < 7; k++) {
				if (!(bits & (1 << k)))
					continue;
				float x = 2.f*(left + (i*6+j)*size)/w - 1.f;
				float y = 1.f - 2.f*(top + k*size)/h;
				float r = x + 2.f*size/w, b = y - 2.f*size/h;
				float box[] = { x,y, x,b, r,y, r,y, x,b, r,b };
				memcpy(v + count, box, sizeof(box));
				count += 12;
			}
		}
	}
	glVertexAttribPointer(0, 2, GL_FLOAT, GL_FALSE, 0, v);
	glDrawArrays(GL_TRIANGLES, 0, count / 2);
}

static GLuint model, flat, target, tex;
enum { SIZE = 896 };

static void setup(GLuint (*shader)(GLenum, const char *))
{
	GLuint depth;

	knot();
	model = program(shader, model_vs, model_fs);
	flat = program(shader, flat_vs, flat_fs);
	/* Keep depth on the private render target, away from linear scanout. */
	glGenTextures(1, &tex);
	glBindTexture(GL_TEXTURE_2D, tex);
	glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, SIZE, SIZE, 0, GL_RGBA, GL_UNSIGNED_BYTE, NULL);
	glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR);
	glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR);
	glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
	glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
	glGenRenderbuffers(1, &depth);
	glBindRenderbuffer(GL_RENDERBUFFER, depth);
	glRenderbufferStorage(GL_RENDERBUFFER, GL_DEPTH_COMPONENT16, SIZE, SIZE);
	glGenFramebuffers(1, &target);
	glBindFramebuffer(GL_FRAMEBUFFER, target);
	glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, tex, 0);
	glFramebufferRenderbuffer(GL_FRAMEBUFFER, GL_DEPTH_ATTACHMENT, GL_RENDERBUFFER, depth);
	if (glCheckFramebufferStatus(GL_FRAMEBUFFER) != GL_FRAMEBUFFER_COMPLETE) {
		puts("error=depth-target");
		exit(1);
	}
	if (test.frames) {
		GLint bits, samples;

		glGetIntegerv(GL_DEPTH_BITS, &bits);
		glGetIntegerv(GL_SAMPLES, &samples);
		printf("offscreen=%dx%d depth_bits=%d samples=%d\n", SIZE, SIZE, bits, samples);
		if (bits != 16 || glGetError() != GL_NO_ERROR)
			exit(1);
	}
	glEnableVertexAttribArray(0);
}

static void render(int w, int h, float t, unsigned frame, unsigned fps)
{
	static const GLfloat quad[] = { -1,-1, 1,-1, -1,1, 1,1 };
	char stats[32];
	int side = w < h ? w : h;
	GLint ink = glGetUniformLocation(flat, "ink");

	glBindFramebuffer(GL_FRAMEBUFFER, target);
	glViewport(0, 0, SIZE, SIZE);
	glClearColor(0, 0, 0, 0);
	glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);
	glEnable(GL_DEPTH_TEST);
	glUseProgram(model);
	glUniform1f(glGetUniformLocation(model, "t"), t);
	glEnableVertexAttribArray(1);
	glEnableVertexAttribArray(2);
	glVertexAttribPointer(0, 3, GL_FLOAT, GL_FALSE, sizeof(*mesh), &mesh[0].p);
	glVertexAttribPointer(1, 3, GL_FLOAT, GL_FALSE, sizeof(*mesh), &mesh[0].n);
	glVertexAttribPointer(2, 1, GL_FLOAT, GL_FALSE, sizeof(*mesh), &mesh[0].along);
	for (unsigned i = 0; i < test.passes; i++) {
		if (i)
			glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);
		glDrawElements(GL_TRIANGLES, RINGS*SIDES*6, GL_UNSIGNED_SHORT, indices);
	}
	glDisableVertexAttribArray(1);
	glDisableVertexAttribArray(2);
	glDisable(GL_DEPTH_TEST);

	glBindFramebuffer(GL_FRAMEBUFFER, 0);
	glClearColor(.027f, .047f, .09f, 1.f);
	glClear(GL_COLOR_BUFFER_BIT);
	glViewport((w-side)/2, (h-side)/2, side, side);
	glUseProgram(flat);
	glUniform3f(ink, -1.f, 0.f, 0.f);
	glVertexAttribPointer(0, 2, GL_FLOAT, GL_FALSE, 0, quad);
	glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);
	glViewport(0, 0, w, h);
	glUniform3f(ink, .91f, .96f, 1.f);
	label("SMOKEMAINLINE", .057f*h, floorf(side/108.f), w, h);
	glUniform3f(ink, .22f, .91f, .78f);
	label("GK20A / MESA", .132f*h, floorf(side/177.f), w, h);
	snprintf(stats, sizeof(stats), "FRAME %06u  /  %02u FPS", frame, fps);
	label(stats, .903f*h, floorf(side/190.f), w, h);
	if (test.frames) {
		/* A high-contrast edge crossing both DSI links. */
		int x = (w - 30) * (.5 + .49 * sin(t * 3.));
		glEnable(GL_SCISSOR_TEST);
		test.bar_x = x;
		glScissor(x, 0, 30, h);
		glClearColor(1.f, 1.f, 1.f, 1.f);
		glClear(GL_COLOR_BUFFER_BIT);
		glDisable(GL_SCISSOR_TEST);
	}
}

static drmModeCrtc *console;
static uint32_t connector;

int panel_size(int fd, int *width, int *height)
{
	drmModeRes *res = drmModeGetResources(fd);

	if (!res || drmIsMaster(fd) != 1)
		return 0;
	for (int i = 0; i < res->count_connectors && !console; ++i) {
		drmModeConnector *c = drmModeGetConnector(fd, res->connectors[i]);

		if (!c)
			continue;
		if (c->connector_type == DRM_MODE_CONNECTOR_DSI &&
		    c->connection == DRM_MODE_CONNECTED && c->encoder_id) {
			drmModeEncoder *e = drmModeGetEncoder(fd, c->encoder_id);
			if (e && e->crtc_id) {
				console = drmModeGetCrtc(fd, e->crtc_id);
				connector = c->connector_id;
			}
			drmModeFreeEncoder(e);
		}
		drmModeFreeConnector(c);
	}
	drmModeFreeResources(res);
	if (!console || !console->mode_valid || !console->buffer_id)
		return 0;

	*width = console->mode.hdisplay;
	*height = console->mode.vdisplay;
	printf("dsi=%dx%d crtc=%u console=%u\n", *width, *height,
	       console->crtc_id, console->buffer_id);
	return 1;
}

static void complete(int fd, unsigned seq, unsigned sec, unsigned us, void *cookie)
{
	*(int *)cookie = 1;
}

static int flip(int fd, uint32_t id)
{
	drmEventContext events = { .version = 2, .page_flip_handler = complete };
	struct pollfd p = { .fd = fd, .events = POLLIN };
	int done = 0;

	if (drmModePageFlip(fd, console->crtc_id, id, DRM_MODE_PAGE_FLIP_EVENT, &done)) {
		perror("page-flip");
		return 0;
	}
	while (!done) {
		int n = poll(&p, 1, 1500);
		if (n < 0 && errno == EINTR)
			continue;
		if (n != 1 || !(p.revents & POLLIN) || drmHandleEvent(fd, &events)) {
			puts("error=flip-event");
			return 0;
		}
	}
	return 1;
}

static int framebuffer(int fd, struct gbm_bo *bo, uint32_t *id)
{
	uint32_t handles[4] = { gbm_bo_get_handle(bo).u32 };
	uint32_t strides[4] = { gbm_bo_get_stride(bo) };
	uint32_t offsets[4] = { gbm_bo_get_offset(bo, 0) };
	uint64_t mod[4] = { gbm_bo_get_modifier(bo) };
	uint32_t flag = mod[0] == DRM_FORMAT_MOD_INVALID || !mod[0] ?
			0 : DRM_MODE_FB_MODIFIERS;

	if (drmModeAddFB2WithModifiers(fd, gbm_bo_get_width(bo), gbm_bo_get_height(bo),
			gbm_bo_get_format(bo), handles, strides, offsets, flag ? mod : NULL,
			id, flag)) {
		perror("add-framebuffer");
		return 0;
	}
	return 1;
}

/* Observe the GPU completion fence without blocking in the implicit run. */
/* Snapshot the kernel writer fence on the actual scanout BO. The GL
 * command fence can cover a different portion of the submission. */
static int writer_fence(struct gbm_bo *bo)
{
	struct dma_buf_export_sync_file args = { .flags = DMA_BUF_SYNC_READ };
	int dma = gbm_bo_get_fd(bo);

	if (dma < 0)
		return -1;
	int ret = ioctl(dma, DMA_BUF_IOCTL_EXPORT_SYNC_FILE, &args);
	close(dma);
	return ret ? -1 : args.fd;
}

static int sample_writer(int fd, unsigned *pending)
{
	struct sync_file_info info = {0};

	if (fd < 0 || ioctl(fd, SYNC_IOC_FILE_INFO, &info) || info.status < 0) {
		puts("error=scanout-writer-fence");
		return 0;
	}
	if (!info.status)
		(*pending)++;
	return 1;
}

static int ready(EGLDisplay dpy, EGLSync sync, int after)
{
	EGLint status = eglClientWaitSync(dpy, sync, 0, 0);
	if (status == EGL_CONDITION_SATISFIED)
		return 1;
	if (status != EGL_TIMEOUT_EXPIRED)
		return 0;
	if (after) {
		test.overdue++;
		return 1;
	}
	test.pending++;
	if (test.explicit_wait) {
		double start = now();
		status = eglClientWaitSync(dpy, sync, 0, 1000000000ULL);
		double wait = now() - start;
		test.waits++;
		if (wait > test.max_wait)
			test.max_wait = wait;
		return status == EGL_CONDITION_SATISFIED;
	}
	return 1;
}

struct cadence {
	double first, previous, longest;
	unsigned pauses;
};

/* Timestamp consecutive completed flips, including waits inside Mesa. */
static void record_flip(struct cadence *c, double stamp)
{
	if (c->previous) {
		double gap = stamp - c->previous;

		if (gap > c->longest)
			c->longest = gap;
		if (gap >= .1)
			c->pauses++;
	} else {
		c->first = stamp;
	}
	c->previous = stamp;
}

static int report_frame(int fd, uint32_t id, unsigned count, unsigned fps,
			const struct cadence *c)
{
	drmModeCrtc *active = drmModeGetCrtc(fd, console->crtc_id);
	int ok = active && active->buffer_id == id;

	if (active)
		drmModeFreeCrtc(active);
	if (!ok) {
		puts("error=unexpected-scanout");
		return 0;
	}
	FILE *fp = fopen("/mesa-frame.tmp", "w");
	if (!fp)
		return 0;
	fprintf(fp, "flips=%u fps=%u crtc=%u fb=%u size=%ux%u "
		"span_ms=%.0f max_gap_ms=%.1f gaps_ge_100ms=%u\n", count, fps,
		console->crtc_id, id, console->mode.hdisplay, console->mode.vdisplay,
		1000. * (c->previous - c->first), 1000. * c->longest, c->pauses);
	return !fclose(fp) && !rename("/mesa-frame.tmp", "/mesa-frame");
}

/* Read our own last GBM front buffer after all timing samples. A white
 * frame would pass a simple bar check, so count complete columns too. */
static int check_bar(int fd, uint32_t id, struct gbm_bo *bo)
{
	drmModeCrtc *crtc = drmModeGetCrtc(fd, console->crtc_id);
	unsigned w = gbm_bo_get_width(bo), h = gbm_bo_get_height(bo);
	unsigned missing = 0, extra = 0;
	uint32_t pitch = gbm_bo_get_stride(bo);
	size_t size = (size_t)pitch * h;
	struct dma_buf_sync sync = { .flags = DMA_BUF_SYNC_START | DMA_BUF_SYNC_READ };
	int active = crtc && crtc->buffer_id == id;

	if (crtc)
		drmModeFreeCrtc(crtc);
	if (!active || gbm_bo_get_format(bo) != GBM_FORMAT_XRGB8888) {
		puts("error=unexpected-scanout");
		return 0;
	}
	if (gbm_bo_get_modifier(bo) != DRM_FORMAT_MOD_LINEAR ||
	    gbm_bo_get_offset(bo, 0) || pitch < 4 * w) {
		puts("error=expected-linear-scanout");
		return 0;
	}
	int dma = gbm_bo_get_fd(bo);
	if (dma < 0) {
		perror("export");
		return 0;
	}
	unsigned char *data = mmap(NULL, size, PROT_READ, MAP_SHARED, dma, 0);
	if (data == MAP_FAILED || ioctl(dma, DMA_BUF_IOCTL_SYNC, &sync)) {
		perror("dma-buf read");
		if (data != MAP_FAILED)
			munmap(data, size);
		close(dma);
		return 0;
	}
	for (unsigned x = 0; x < w; x++) {
		unsigned white = 0;
		for (unsigned y = 0; y < h; y++) {
			uint32_t *row = (uint32_t *)(data + y * pitch);
			white += (row[x] & 0x00ffffff) == 0x00ffffff;
		}
		if (x >= test.bar_x && x < test.bar_x + 30)
			missing += h - white;
		else
			extra += white == h;
	}
	sync.flags = DMA_BUF_SYNC_END | DMA_BUF_SYNC_READ;
	int ret = ioctl(dma, DMA_BUF_IOCTL_SYNC, &sync);
	munmap(data, size);
	close(dma);
	if (ret) {
		perror("dma-buf end read");
		return 0;
	}
	printf("scanout_fb=%u bar_x=%d expected_pixels=%u missing=%u extra_white_columns=%u\n",
	       id, test.bar_x, h * 30, missing, extra);
	return !missing && !extra;
}

int show_scene(int fd, EGLDisplay display, EGLSurface surface, struct gbm_surface *window,
	       GLuint (*shader)(GLenum, const char *), unsigned frames,
	       unsigned passes, int explicit_wait)
{
	struct cadence timing = {0};
	struct gbm_bo *front = NULL;
	uint32_t current = 0;
	unsigned count = 0, last = 0, fps = 0;
	int success = 0;

	test.frames = frames;
	test.passes = passes;
	test.explicit_wait = explicit_wait;
	signal(SIGTERM, stop);
	signal(SIGINT, stop);
	setup(shader);
	double start = now(), sample = start;

	for (;;) {
		double begin = now();
		struct gbm_bo *next;
		uint32_t id = 0;

		if (test.frames && count == test.frames) {
			success = check_bar(fd, current, front);
			break;
		}
		if (stopped || begin - start >= 900.) {
			success = !test.frames && count > 0;
			break;
		}
		render(console->mode.hdisplay, console->mode.vdisplay, begin - start, count, fps);
		EGLSync sync = EGL_NO_SYNC;
		if (test.frames) {
			sync = eglCreateSync(display, EGL_SYNC_FENCE, NULL);
			if (sync == EGL_NO_SYNC) {
				printf("error=create-fence egl=0x%x\n", eglGetError());
				break;
			}
			glFlush();
		}
		if (glGetError() != GL_NO_ERROR || !eglSwapBuffers(display, surface)) {
			printf("error=render egl=0x%x\n", eglGetError());
			if (sync)
				eglDestroySync(display, sync);
			break;
		}
		next = gbm_surface_lock_front_buffer(window);
		if (!next) {
			puts("error=front-buffer");
			if (sync)
				eglDestroySync(display, sync);
			break;
		}
		if (test.frames && !count)
			printf("scanout=%ux%u bpp=%u planes=%d stride=%u offset=%u format=%08x modifier=%llx\n",
			       gbm_bo_get_width(next), gbm_bo_get_height(next), gbm_bo_get_bpp(next),
			       gbm_bo_get_plane_count(next), gbm_bo_get_stride(next), gbm_bo_get_offset(next, 0),
			       gbm_bo_get_format(next), (unsigned long long)gbm_bo_get_modifier(next));
		int writer = sync ? writer_fence(next) : -1;
		if (!framebuffer(fd, next, &id) ||
		    (sync && !ready(display, sync, 0)) ||
		    (sync && !sample_writer(writer, &test.writer_pending)) || !flip(fd, id)) {
			if (writer >= 0)
				close(writer);
			if (sync)
				eglDestroySync(display, sync);
			if (id)
				drmModeRmFB(fd, id);
			gbm_surface_release_buffer(window, next);
			break;
		}
		double end = now();
		int writer_ok = 1;
		if (writer >= 0) {
			writer_ok = sample_writer(writer, &test.writer_late);
			close(writer);
			if (writer_ok)
				test.checked++;
		}
		record_flip(&timing, end);
		if (front) {
			drmModeRmFB(fd, current);
			gbm_surface_release_buffer(window, front);
		}
		front = next;
		current = id;
		count++;
		if (sync) {
			int ok = ready(display, sync, 1);
			eglDestroySync(display, sync);
			if (!ok || !writer_ok)
				break;
		}
		if (end - sample >= 1. || count == 1) {
			if (count > 1)
				fps = (unsigned)((count - last) / (end - sample) + .5);
			if (!test.frames && !report_frame(fd, current, count, fps, &timing))
				break;
			sample = end;
			last = count;
		}
		/* Limit load on the passively cooled tablet. */
		double left = 1. / 30. - (now() - begin);
		if (left > 0.)
			usleep((useconds_t)(left * 1e6));
	}
	if (front) {
		if (!flip(fd, console->buffer_id) &&
		    drmModeSetCrtc(fd, console->crtc_id, console->buffer_id,
				   console->x, console->y, &connector, 1, &console->mode)) {
			perror("restore-console");
			success = 0;
		} else {
			puts("console=restored");
		}
		drmModeRmFB(fd, current);
		gbm_surface_release_buffer(window, front);
	}
	if (test.frames) {
		printf("writer_samples=%u pending_before_flip=%u pending_after_event=%u\n",
		       test.checked, test.writer_pending, test.writer_late);
		printf("sync=%s passes=%u frames=%u pending=%u waits=%u max_wait_ms=%.2f "
		       "pending_after_flip=%u span_ms=%.1f max_gap_ms=%.1f gaps_ge_100ms=%u\n",
		       test.explicit_wait ? "explicit" : "implicit", test.passes, count,
		       test.pending, test.waits, 1000. * test.max_wait, test.overdue,
		       1000. * (timing.previous - timing.first), 1000. * timing.longest, timing.pauses);
	}
	drmModeFreeCrtc(console);
	return success;
}
