/*
 * camera.mt8173.so wrapper for h3000s (Android 8.1 HIDL camera provider
 * + 7.0 MTK legacy camera HAL).
 *
 * Problem: Android 8.1's camera.device@1.0-impl.so passes its CameraDevice
 * pointer as "user" to camera_device_ops.set_callbacks(), and its
 * sGetMemory/sNotifyCb/sDataCb callbacks dereference that user pointer.
 * MTK's 7.0 HAL (libcam.client.so) was written for Android 7.0 where the
 * framework callbacks ignored "user", so it calls get_memory() with
 * user = NULL -> SIGSEGV in CameraDevice::sGetMemory() on startPreview().
 *
 * Fix: intercept at the C ABI boundary (camera_device_ops). We replace
 * set_callbacks and hand the real HAL wrapper callbacks that ignore the
 * HAL's "user" argument and pass the saved real user (CameraDevice*)
 * instead. All other ops are forwarded to the real HAL module.
 *
 * The original module is installed as camera.mt8173_real.so.
 */
typedef unsigned char u8;
typedef unsigned int u32;
typedef unsigned short u16;
typedef int i32;
typedef long long i64;
typedef unsigned long usize;

extern void* dlopen(const char* filename, int flag);
extern void* dlsym(void* handle, const char* symbol);
#define RTLD_NOW 2

struct hw_module_t;
struct hw_device_t;

typedef struct hw_module_methods_t {
    int (*open)(const struct hw_module_t* module, const char* id,
                struct hw_device_t** device);
} hw_module_methods_t;

typedef struct hw_module_t {
    u32 tag;
    u16 module_api_version;
    u16 hal_api_version;
    const char* id;
    const char* name;
    const char* author;
    hw_module_methods_t* methods;
    void* dso;
    u32 reserved[32 - 7];
} hw_module_t;

typedef struct hw_device_t {
    u32 tag;
    u32 version;
    struct hw_module_t* module;
    u32 reserved[12];
    int (*close)(struct hw_device_t* device);
} hw_device_t;

typedef struct camera_memory {
    void* data;
    usize size;
    void* handle;
    void (*release)(struct camera_memory* mem);
} camera_memory_t;

typedef struct camera_frame_metadata {
    i32 number_of_faces;
    void* faces;
} camera_frame_metadata_t;

typedef camera_memory_t* (*camera_request_memory)(int fd, usize buf_size,
        unsigned int num_bufs, void* user);
typedef void (*camera_notify_callback)(i32 msg_type, i32 ext1, i32 ext2, void* user);
typedef void (*camera_data_callback)(i32 msg_type, const camera_memory_t* data,
        unsigned int index, camera_frame_metadata_t* metadata, void* user);
typedef void (*camera_data_timestamp_callback)(i64 timestamp, i32 msg_type,
        const camera_memory_t* data, unsigned int index, void* user);

struct preview_stream_ops;
struct camera_device;

typedef struct camera_device_ops {
    int (*set_preview_window)(struct camera_device*, struct preview_stream_ops* window);
    void (*set_callbacks)(struct camera_device*, camera_notify_callback notify_cb,
            camera_data_callback data_cb, camera_data_timestamp_callback data_cb_timestamp,
            camera_request_memory get_memory, void* user);
    void (*enable_msg_type)(struct camera_device*, i32 msg_type);
    void (*disable_msg_type)(struct camera_device*, i32 msg_type);
    int (*msg_type_enabled)(struct camera_device*, i32 msg_type);
    int (*start_preview)(struct camera_device*);
    void (*stop_preview)(struct camera_device*);
    int (*preview_enabled)(struct camera_device*);
    int (*store_meta_data_in_buffers)(struct camera_device*, int enable);
    int (*start_recording)(struct camera_device*);
    void (*stop_recording)(struct camera_device*);
    int (*recording_enabled)(struct camera_device*);
    void (*release_recording_frame)(struct camera_device*, const void* opaque);
    int (*auto_focus)(struct camera_device*);
    int (*cancel_auto_focus)(struct camera_device*);
    int (*take_picture)(struct camera_device*);
    int (*cancel_picture)(struct camera_device*);
    int (*set_parameters)(struct camera_device*, const char* parms);
    char* (*get_parameters)(struct camera_device*);
    void (*put_parameters)(struct camera_device*, char*);
    int (*send_command)(struct camera_device*, i32 cmd, i32 arg1, i32 arg2);
    void (*release)(struct camera_device*);
    int (*dump)(struct camera_device*, int fd);
} camera_device_ops_t;

typedef struct camera_device {
    hw_device_t common;
    camera_device_ops_t* ops;
    void* priv;
} camera_device_t;

typedef struct camera_module {
    hw_module_t common;
    int (*get_number_of_cameras)(void);
    int (*get_camera_info)(int camera_id, void* info);
    int (*set_callbacks)(const void* callbacks);
    void (*get_vendor_tag_ops)(void* ops);
    int (*open_legacy)(const struct hw_module_t* module, const char* id,
            u32 halVersion, struct hw_device_t** device);
    int (*set_torch_mode)(const char* camera_id, unsigned char enabled);
    int (*init)(void);
    void* reserved[5];
} camera_module_t;

static void bytes_copy(void* dst, const void* src, usize n)
{
    volatile u8* d = (volatile u8*)dst;
    const volatile u8* s = (const volatile u8*)src;
    usize i;
    for (i = 0; i < n; i++) d[i] = s[i];
}

/* ---- saved real callbacks / user (from Android 8.1 impl) ---- */
static void* g_user;
static camera_notify_callback g_notify;
static camera_data_callback g_data;
static camera_data_timestamp_callback g_data_ts;
static camera_request_memory g_get_memory;

static camera_memory_t* w_get_memory(int fd, usize buf_size, unsigned int num_bufs, void* unused)
{
    (void)unused;
    if (!g_get_memory) return (camera_memory_t*)0;
    return g_get_memory(fd, buf_size, num_bufs, g_user);
}
static void w_notify(i32 t, i32 a, i32 b, void* unused)
{
    (void)unused;
    if (g_notify) g_notify(t, a, b, g_user);
}
static void w_data(i32 t, const camera_memory_t* data, unsigned int index,
        camera_frame_metadata_t* meta, void* unused)
{
    (void)unused;
    if (g_data) g_data(t, data, index, meta, g_user);
}
static void w_data_ts(i64 ts, i32 t, const camera_memory_t* data, unsigned int index, void* unused)
{
    (void)unused;
    if (g_data_ts) g_data_ts(ts, t, data, index, g_user);
}

/* ---- preview_stream_ops wrapper + fake ANativeWindowBuffer ----
 * MTK 7.0 libcam.client treats the buffer_handle_t* returned by
 * dequeue_buffer() as &ANativeWindowBuffer::handle (Android 7.0 layout:
 * android_native_base_t + width/height/stride/format/usage + handle@0x3c)
 * and does container_of() + sp<> inc/decStrong via common.incRef/decRef.
 * Android 8.1's CameraDevice::sDequeueBuffer returns a std::map slot
 * instead, so we rebuild a 7.0-shaped ANativeWindowBuffer around the real
 * handle and translate pointers on enqueue/cancel. */
typedef void* buffer_handle_t_;  /* native_handle_t* (opaque) */
typedef buffer_handle_t_* buffer_handle_t;

struct preview_stream_ops {
    int (*dequeue_buffer)(struct preview_stream_ops* w,
            buffer_handle_t** buffer, int* stride);
    int (*enqueue_buffer)(struct preview_stream_ops* w,
            buffer_handle_t* buffer);
    int (*cancel_buffer)(struct preview_stream_ops* w,
            buffer_handle_t* buffer);
    int (*set_buffer_count)(struct preview_stream_ops* w, int count);
    int (*set_buffers_geometry)(struct preview_stream_ops* pw,
            int w, int h, int format);
    int (*set_crop)(struct preview_stream_ops* w,
            int left, int top, int right, int bottom);
    int (*set_usage)(struct preview_stream_ops* w, int usage);
    int (*set_swap_interval)(struct preview_stream_ops* w, int interval);
    int (*get_min_undequeued_buffer_count)(const struct preview_stream_ops* w,
            int* count);
    int (*lock_buffer)(struct preview_stream_ops* w,
            buffer_handle_t* buffer);
    int (*set_timestamp)(struct preview_stream_ops* w, i64 timestamp);
};

struct fake_anwb {                 /* Android 7.0 ANativeWindowBuffer layout */
    int magic;                     /* 0x00 */
    int version;                   /* 0x04 */
    void* reserved[4];             /* 0x08 */
    void (*incRef)(void* base);    /* 0x18 */
    void (*decRef)(void* base);    /* 0x1c */
    int width;                     /* 0x20 */
    int height;                    /* 0x24 */
    int stride;                    /* 0x28 */
    int format;                    /* 0x2c */
    int usage;                     /* 0x30 */
    void* reserved2[2];            /* 0x34 */
    buffer_handle_t handle;        /* 0x3c  (buffer_handle_t == native_handle_t*) */
    void* reserved_proc[8];
    /* our metadata */
    buffer_handle_t* real_slot;
    int in_use;
};

#define MAX_ANWB 16
static struct fake_anwb g_bufs[MAX_ANWB];
static struct preview_stream_ops* g_real_win;
static int g_win_w, g_win_h, g_win_fmt;
static int g_anwb_inited;

static void f_incRef(void* base) { (void)base; }
static void f_decRef(void* base) { (void)base; }

static void anwb_init_all(void)
{
    int i;
    if (g_anwb_inited) return;
    for (i = 0; i < MAX_ANWB; i++) {
        g_bufs[i].magic = ('B'<<24)|('U'<<16)|('F'<<8)|'f';
        g_bufs[i].version = (int)sizeof(struct fake_anwb);
        g_bufs[i].incRef = f_incRef;
        g_bufs[i].decRef = f_decRef;
        g_bufs[i].in_use = 0;
        g_bufs[i].real_slot = (buffer_handle_t*)0;
    }
    g_anwb_inited = 1;
}

static struct fake_anwb* anwb_for_slot(buffer_handle_t* slot, int stride)
{
    int i;
    struct fake_anwb* e = (struct fake_anwb*)0;
    anwb_init_all();
    for (i = 0; i < MAX_ANWB; i++)
        if (g_bufs[i].real_slot == slot) { e = &g_bufs[i]; break; }
    if (!e) {
        for (i = 0; i < MAX_ANWB; i++)
            if (!g_bufs[i].in_use) { e = &g_bufs[i]; break; }
        if (!e) e = &g_bufs[0];
        e->real_slot = slot;
    }
    e->in_use = 1;
    e->handle = *slot;
    if (stride >= 0) e->stride = stride;
    e->width = g_win_w;
    e->height = g_win_h;
    e->format = g_win_fmt;
    return e;
}

static struct fake_anwb* anwb_from_ptr(buffer_handle_t* p)
{
    int i;
    for (i = 0; i < MAX_ANWB; i++)
        if (&g_bufs[i].handle == p) return &g_bufs[i];
    return (struct fake_anwb*)0;
}

static int f_dequeue(struct preview_stream_ops* w, buffer_handle_t** buffer, int* stride)
{
    buffer_handle_t* slot = (buffer_handle_t*)0;
    int rc;
    struct fake_anwb* e;
    (void)w;
    if (!g_real_win || !g_real_win->dequeue_buffer) return -1;
    rc = g_real_win->dequeue_buffer(g_real_win, &slot, stride);
    if (rc != 0 || slot == 0) { *buffer = (buffer_handle_t*)0; return rc; }
    e = anwb_for_slot(slot, *stride);
    *buffer = &e->handle;
    return 0;
}
static int f_enqueue(struct preview_stream_ops* w, buffer_handle_t* b)
{
    struct fake_anwb* e = anwb_from_ptr(b);
    (void)w;
    if (!g_real_win || !g_real_win->enqueue_buffer) return -1;
    if (!e) return -1;
    return g_real_win->enqueue_buffer(g_real_win, e->real_slot);
}
static int f_cancel(struct preview_stream_ops* w, buffer_handle_t* b)
{
    struct fake_anwb* e = anwb_from_ptr(b);
    (void)w;
    if (!g_real_win || !g_real_win->cancel_buffer) return 0;
    if (!e) return 0;
    e->in_use = 0;
    return g_real_win->cancel_buffer(g_real_win, e->real_slot);
}
static int f_set_buffer_count(struct preview_stream_ops* w, int count)
{ (void)w; return g_real_win && g_real_win->set_buffer_count ? g_real_win->set_buffer_count(g_real_win, count) : 0; }
static int f_set_buffers_geometry(struct preview_stream_ops* w, int ww, int hh, int fmt)
{
    (void)w;
    g_win_w = ww; g_win_h = hh; g_win_fmt = fmt;
    return g_real_win && g_real_win->set_buffers_geometry ? g_real_win->set_buffers_geometry(g_real_win, ww, hh, fmt) : 0;
}
static int f_set_crop(struct preview_stream_ops* w, int l, int t, int r, int b)
{ (void)w; return g_real_win && g_real_win->set_crop ? g_real_win->set_crop(g_real_win, l, t, r, b) : 0; }
static int f_set_usage(struct preview_stream_ops* w, int usage)
{ (void)w; return g_real_win && g_real_win->set_usage ? g_real_win->set_usage(g_real_win, usage) : 0; }
static int f_set_swap_interval(struct preview_stream_ops* w, int interval)
{ (void)w; return g_real_win && g_real_win->set_swap_interval ? g_real_win->set_swap_interval(g_real_win, interval) : 0; }
static int f_get_min_undequeued(const struct preview_stream_ops* w, int* count)
{ (void)w; return g_real_win && g_real_win->get_min_undequeued_buffer_count ? g_real_win->get_min_undequeued_buffer_count(g_real_win, count) : 0; }
static int f_lock_buffer(struct preview_stream_ops* w, buffer_handle_t* b)
{
    struct fake_anwb* e = anwb_from_ptr(b);
    (void)w;
    if (!g_real_win || !g_real_win->lock_buffer) return 0;
    if (!e) return 0;
    return g_real_win->lock_buffer(g_real_win, e->real_slot);
}
static int f_set_timestamp(struct preview_stream_ops* w, i64 ts)
{ (void)w; return g_real_win && g_real_win->set_timestamp ? g_real_win->set_timestamp(g_real_win, ts) : 0; }

static struct preview_stream_ops g_fake_ops = {
    f_dequeue, f_enqueue, f_cancel, f_set_buffer_count, f_set_buffers_geometry,
    f_set_crop, f_set_usage, f_set_swap_interval, f_get_min_undequeued,
    f_lock_buffer, f_set_timestamp
};

/* ---- wrapper device ---- */
typedef struct wrap_dev {
    camera_device_t pub;
    camera_device_t* real;
    camera_device_ops_t ops;
} wrap_dev_t;

static wrap_dev_t g_wrap;
static camera_device_t* g_real;

static void w_set_callbacks(camera_device_t* d, camera_notify_callback notify_cb,
        camera_data_callback data_cb, camera_data_timestamp_callback data_cb_ts,
        camera_request_memory get_memory, void* user)
{
    g_user = user;
    g_notify = notify_cb;
    g_data = data_cb;
    g_data_ts = data_cb_ts;
    g_get_memory = get_memory;
    if (g_real && g_real->ops && g_real->ops->set_callbacks) {
        g_real->ops->set_callbacks(g_real, w_notify, w_data, w_data_ts,
                w_get_memory, user);
    }
}

static int w_set_preview_window(camera_device_t* d, struct preview_stream_ops* w)
{
    g_real_win = w;
    return g_real->ops->set_preview_window(g_real, &g_fake_ops);
}
static void w_enable_msg_type(camera_device_t* d, i32 t)
{ g_real->ops->enable_msg_type(g_real, t); }
static void w_disable_msg_type(camera_device_t* d, i32 t)
{ g_real->ops->disable_msg_type(g_real, t); }
static int w_msg_type_enabled(camera_device_t* d, i32 t)
{ return g_real->ops->msg_type_enabled(g_real, t); }
static int w_start_preview(camera_device_t* d)
{ return g_real->ops->start_preview(g_real); }
static void w_stop_preview(camera_device_t* d)
{ g_real->ops->stop_preview(g_real); }
static int w_preview_enabled(camera_device_t* d)
{ return g_real->ops->preview_enabled(g_real); }
static int w_store_meta_data_in_buffers(camera_device_t* d, int en)
{ return g_real->ops->store_meta_data_in_buffers(g_real, en); }
static int w_start_recording(camera_device_t* d)
{ return g_real->ops->start_recording(g_real); }
static void w_stop_recording(camera_device_t* d)
{ g_real->ops->stop_recording(g_real); }
static int w_recording_enabled(camera_device_t* d)
{ return g_real->ops->recording_enabled(g_real); }
static void w_release_recording_frame(camera_device_t* d, const void* op)
{ g_real->ops->release_recording_frame(g_real, op); }
static int w_auto_focus(camera_device_t* d)
{ return g_real->ops->auto_focus(g_real); }
static int w_cancel_auto_focus(camera_device_t* d)
{ return g_real->ops->cancel_auto_focus(g_real); }
static int w_take_picture(camera_device_t* d)
{ return g_real->ops->take_picture(g_real); }
static int w_cancel_picture(camera_device_t* d)
{ return g_real->ops->cancel_picture(g_real); }
static int w_set_parameters(camera_device_t* d, const char* p)
{ return g_real->ops->set_parameters(g_real, p); }
static char* w_get_parameters(camera_device_t* d)
{ return g_real->ops->get_parameters(g_real); }
static void w_put_parameters(camera_device_t* d, char* p)
{ g_real->ops->put_parameters(g_real, p); }
static int w_send_command(camera_device_t* d, i32 cmd, i32 a1, i32 a2)
{ return g_real->ops->send_command(g_real, cmd, a1, a2); }
static void w_release(camera_device_t* d)
{ if (g_real && g_real->ops && g_real->ops->release) g_real->ops->release(g_real); }
static int w_dump(camera_device_t* d, int fd)
{ if (g_real && g_real->ops && g_real->ops->dump) return g_real->ops->dump(g_real, fd); return 0; }
static int w_close(hw_device_t* hw)
{
    if (g_real && g_real->common.close) return g_real->common.close(&g_real->common);
    return 0;
}

static camera_device_ops_t g_fwd_ops = {
    w_set_preview_window, w_set_callbacks, w_enable_msg_type, w_disable_msg_type,
    w_msg_type_enabled, w_start_preview, w_stop_preview, w_preview_enabled,
    w_store_meta_data_in_buffers, w_start_recording, w_stop_recording,
    w_recording_enabled, w_release_recording_frame, w_auto_focus, w_cancel_auto_focus,
    w_take_picture, w_cancel_picture, w_set_parameters, w_get_parameters,
    w_put_parameters, w_send_command, w_release, w_dump
};

/* ---- real module ---- */
static void* g_real_handle;
static hw_module_t* g_real_mod;

static int load_real(void)
{
    if (g_real_mod) return 0;
    g_real_handle = dlopen("/vendor/lib/hw/camera.mt8173_real.so", RTLD_NOW);
    if (!g_real_handle)
        g_real_handle = dlopen("/system/vendor/lib/hw/camera.mt8173_real.so", RTLD_NOW);
    if (!g_real_handle)
        g_real_handle = dlopen("/system/lib/hw/camera.mt8173_real.so", RTLD_NOW);
    if (!g_real_handle) return -1;
    g_real_mod = (hw_module_t*)dlsym(g_real_handle, "HMI");
    if (!g_real_mod) return -1;
    return 0;
}

static int w_open(const hw_module_t* module, const char* id, hw_device_t** device)
{
    camera_device_t* real = (camera_device_t*)0;
    int rc;

    (void)module;
    if (load_real() != 0) return -1;
    if (!g_real_mod->methods || !g_real_mod->methods->open) return -1;
    rc = g_real_mod->methods->open(g_real_mod, id, (hw_device_t**)&real);
    if (rc != 0 || !real) return rc ? rc : -1;
    g_real = real;

    bytes_copy(&g_wrap.pub.common, &real->common, sizeof(hw_device_t));
    g_wrap.pub.common.close = w_close;
    bytes_copy(&g_wrap.ops, &g_fwd_ops, sizeof(camera_device_ops_t));
    g_wrap.pub.ops = &g_wrap.ops;
    g_wrap.pub.priv = real->priv;
    g_wrap.real = real;

    *device = (hw_device_t*)&g_wrap.pub;
    return 0;
}

static hw_module_methods_t g_methods = { w_open };

/* Exported HAL module info, filled from the real module at load time */
camera_module_t HMI __attribute__((visibility("default")));

static void __attribute__((constructor)) wrap_init(void)
{
    if (load_real() == 0) {
        bytes_copy(&HMI, g_real_mod, sizeof(camera_module_t));
        HMI.common.methods = &g_methods;
        HMI.common.dso = (void*)0;
    }
}
