#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <dlfcn.h>
#include <pthread.h>
#include <android/log.h>

// Adapted from MIUI10_mic/audio_ql_hal.c for h3000s LineageOS 15.1
// audioserver is 32-bit; audio_hw_device struct offsets verified against lineage-15.1 audio.h
#define LOG_TAG "AudioQLHAL"
#define ALOGI(...) __android_log_print(ANDROID_LOG_INFO, LOG_TAG, __VA_ARGS__)
#define ALOGW(...) __android_log_print(ANDROID_LOG_WARN, LOG_TAG, __VA_ARGS__)
#define ALOGE(...) __android_log_print(ANDROID_LOG_ERROR, LOG_TAG, __VA_ARGS__)

#define ORIG_HAL_PATH "/system/vendor/lib/hw/audio.primary.mt8173_hw.so"
#define QL_LIB_PATH   "/system/lib/libqlvoicecontrol.so"

#define AUDIO_DEVICE_BIT_IN             0x80000000U
#define AUDIO_DEVICE_IN_BUILTIN_MIC     (AUDIO_DEVICE_BIT_IN | 0x4U)
#define AUDIO_DEVICE_IN_BACK_MIC        (AUDIO_DEVICE_BIT_IN | 0x80U)

/* Minimal ABI-exact AOSP N 32-bit structs (verified against audio.primary.mt8173.so) */
struct hw_module_t;
struct hw_device_t;

typedef struct hw_module_methods_t {
    int (*open)(const struct hw_module_t *module, const char *id, struct hw_device_t **device);
} hw_module_methods_t;

typedef struct hw_module_t {
    uint32_t tag;
    uint16_t module_api_version;
    uint16_t hal_api_version;
    const char *id;
    const char *name;
    const char *author;
    struct hw_module_methods_t *methods;
    void *dso;
    uint32_t reserved[32 - 7];
} hw_module_t;

typedef struct hw_device_t {
    uint32_t tag;
    uint32_t version;
    struct hw_module_t *module;
    uint32_t reserved[12];
    int (*close)(struct hw_device_t *device);
} hw_device_t; /* 64 bytes (0x40) on 32-bit */

/* audio_stream_common: same first 64 bytes as hw_device_t? Actually audio_stream_t is:
 * 0x00 get_sample_rate, 0x04 set_sample_rate, 0x08 get_buffer_size, 0x0c get_channels,
 * 0x10 get_format, 0x14 set_format, 0x18 standby, 0x1c dump, 0x20 get_device, 0x24 set_device,
 * 0x28 set_parameters, 0x2c get_parameters, 0x30 add_audio_effect, 0x34 remove_audio_effect
 */
typedef struct audio_stream_common_32 {
    uint32_t (*get_sample_rate)(const void *stream);
    int      (*set_sample_rate)(void *stream, uint32_t rate);
    size_t   (*get_buffer_size)(const void *stream);
    uint32_t (*get_channels)(const void *stream);
    int      (*get_format)(const void *stream);
    int      (*set_format)(void *stream, int format);
    int      (*standby)(void *stream);
    int      (*dump)(const void *stream, int fd);
    uint32_t (*get_device)(const void *stream);
    int      (*set_device)(void *stream, uint32_t device);
    int      (*set_parameters)(void *stream, const char *kvpairs);
    char*    (*get_parameters)(const void *stream, const char *keys);
    int      (*add_audio_effect)(const void *stream, void *effect);
    int      (*remove_audio_effect)(const void *stream, void *effect);
} audio_stream_common_32_t; /* 14 * 4 = 56 bytes (0x38)! */

typedef struct audio_stream_in_32 {
    audio_stream_common_32_t common; /* 0x00..0x34 */
    int     (*set_gain)(void *stream, float gain);           /* 0x38 */
    ssize_t (*read)(void *stream, void *buffer, size_t bytes); /* 0x3c */
    uint32_t (*get_input_frames_lost)(void *stream);         /* 0x40 */
    int     (*get_capture_position)(const void *stream, int64_t *frames, int64_t *time); /* 0x44 */
} audio_stream_in_32_t;

typedef struct audio_hw_device_32 {
    hw_device_t common;                  /* 0x00..0x3f */
    uint32_t (*get_supported_devices)(const void *dev); /* 0x40 */
    int (*init_check)(const void *dev);                 /* 0x44 */
    int (*set_voice_volume)(void *dev, float v);        /* 0x48 */
    int (*set_master_volume)(void *dev, float v);       /* 0x4c */
    int (*get_master_volume)(void *dev, float *v);      /* 0x50 */
    int (*set_mode)(void *dev, int mode);               /* 0x54 */
    int (*set_mic_mute)(void *dev, int state);          /* 0x58 */
    int (*get_mic_mute)(const void *dev, int *state);   /* 0x5c */
    int (*set_parameters)(void *dev, const char *kv);   /* 0x60 */
    char* (*get_parameters)(const void *dev, const char *k); /* 0x64 */
    size_t (*get_input_buffer_size)(const void *dev, const void *cfg); /* 0x68 */
    int (*open_output_stream)(void *dev, int h, uint32_t d, int f, void *c, void **s, const char *a); /* 0x6c */
    void (*close_output_stream)(void *dev, void *s);    /* 0x70 */
    int (*open_input_stream)(void *dev, int handle, uint32_t devices, void *config,
                             void **stream_in, int flags, const char *address, int source); /* 0x74 */
    void (*close_input_stream)(void *dev, void *stream_in); /* 0x78 */
    int (*dump)(const void *dev, int fd);               /* 0x7c */
} audio_hw_device_32_t;

/* QuickLogic state */
typedef int (*fn_ql_init_t)(int mode, void **cbs);
typedef int (*fn_ql_cmd_t)(int cmd, int arg);

static pthread_mutex_t g_lock = PTHREAD_MUTEX_INITIALIZER;
static void *g_orig_hal = NULL;
static hw_module_t *g_orig_hmi = NULL;

static void *g_ql_lib = NULL;
static fn_ql_init_t p_ql_init = NULL;
static fn_ql_cmd_t  p_ql_cmd  = NULL;
static volatile int g_ql_ready = 0;
static volatile int g_ql_started = 0;
static volatile int g_ql_streaming = 0;

static void cb_evt(int evt, int info) {
    ALOGI("QL event evt=%d (0x%x) info=%d (0x%x)", evt, evt, info, info);
    if (evt == 10001 || evt == 0x2711) {
        __atomic_store_n(&g_ql_ready, 1, __ATOMIC_RELEASE);
    }
}
static void cb_aud(void *p, int len) { (void)p; (void)len; }
static void cb_sys(void *p) { (void)p; }
static void cb_un(void) {}

static void *g_ql_cbs[4] = { (void*)cb_evt, (void*)cb_aud, (void*)cb_sys, (void*)cb_un };

static void *ql_init_worker(void *arg) {
    (void)arg;
    for (int i = 0; i < 40; i++) {
        if (access("/dev/qls3voice_cmd", F_OK) == 0 && access("/vendor/firmware/Shub.bin", R_OK) == 0)
            break;
        usleep(250000);
    }
    if (!g_ql_lib) {
        g_ql_lib = dlopen(QL_LIB_PATH, RTLD_NOW);
        if (!g_ql_lib) {
            ALOGE("dlopen %s failed: %s", QL_LIB_PATH, dlerror());
            return NULL;
        }
        p_ql_init = (fn_ql_init_t)dlsym(g_ql_lib, "InitializeVoiceSystem");
        p_ql_cmd  = (fn_ql_cmd_t)dlsym(g_ql_lib, "SendVoiceCtrlCommand");
    }
    if (!p_ql_init || !p_ql_cmd) {
        ALOGE("QuickLogic dlsym failed");
        return NULL;
    }
    ALOGI("Calling InitializeVoiceSystem(9)...");
    int r = p_ql_init(9, g_ql_cbs);
    ALOGI("InitializeVoiceSystem(9) returned %d", r);
    return NULL;
}

static void ensure_ql_init_async(void) {
    if (__atomic_exchange_n(&g_ql_started, 1, __ATOMIC_ACQ_REL) == 0) {
        pthread_t th;
        pthread_attr_t attr;
        pthread_attr_init(&attr);
        pthread_attr_setdetachstate(&attr, PTHREAD_CREATE_DETACHED);
        pthread_create(&th, &attr, ql_init_worker, NULL);
        pthread_attr_destroy(&attr);
    }
}

static void ql_wait_ready(void) {
    ensure_ql_init_async();
    for (int i = 0; i < 60 && !__atomic_load_n(&g_ql_ready, __ATOMIC_ACQUIRE); i++) {
        usleep(100000);
    }
}

static void ql_set_streaming(int on) {
    pthread_mutex_lock(&g_lock);
    if (on && !g_ql_streaming) {
        pthread_mutex_unlock(&g_lock);
        ql_wait_ready();
        pthread_mutex_lock(&g_lock);
        if (!g_ql_streaming && p_ql_cmd) {
            int r3  = p_ql_cmd(3, 0);
            int r14 = p_ql_cmd(14, 0);
            int r6  = p_ql_cmd(6, 0);
            ALOGI("QL ON: STOP=%d CFG_AUD_ONLY=%d AUD_REQ=%d", r3, r14, r6);
            g_ql_streaming = 1;
            usleep(60000);
        }
    } else if (!on && g_ql_streaming) {
        if (p_ql_cmd) {
            int r3 = p_ql_cmd(3, 0);
            ALOGI("QL OFF: STOP=%d", r3);
        }
        g_ql_streaming = 0;
    }
    pthread_mutex_unlock(&g_lock);
}

/* Hooked audio_hw_device & audio_stream_in functions */
static int (*orig_open_input_stream)(void*, int, uint32_t, void*, void**, int, const char*, int) = NULL;
static void (*orig_close_input_stream)(void*, void*) = NULL;
static int (*orig_in_standby)(void*) = NULL;
static ssize_t (*orig_in_read)(void*, void*, size_t) = NULL;

#define MAX_STREAMS 16
typedef struct {
    void *stream;
    int   is_builtin;
    int   active;
} tracked_in_t;
static tracked_in_t g_streams[MAX_STREAMS];
static pthread_mutex_t g_stream_lock = PTHREAD_MUTEX_INITIALIZER;

static void update_streaming_from_table_locked(void) {
    int any = 0;
    for (int i = 0; i < MAX_STREAMS; i++) {
        if (g_streams[i].stream && g_streams[i].is_builtin && g_streams[i].active) {
            any = 1;
            break;
        }
    }
    ql_set_streaming(any);
}

static ssize_t wrap_in_read(void *stream, void *buffer, size_t bytes) {
    pthread_mutex_lock(&g_stream_lock);
    for (int i = 0; i < MAX_STREAMS; i++) {
        if (g_streams[i].stream == stream && g_streams[i].is_builtin && !g_streams[i].active) {
            g_streams[i].active = 1;
            update_streaming_from_table_locked();
            break;
        }
    }
    pthread_mutex_unlock(&g_stream_lock);
    return orig_in_read ? orig_in_read(stream, buffer, bytes) : -1;
}

static int wrap_in_standby(void *stream) {
    int ret = orig_in_standby ? orig_in_standby(stream) : 0;
    pthread_mutex_lock(&g_stream_lock);
    for (int i = 0; i < MAX_STREAMS; i++) {
        if (g_streams[i].stream == stream && g_streams[i].active) {
            g_streams[i].active = 0;
            update_streaming_from_table_locked();
            break;
        }
    }
    pthread_mutex_unlock(&g_stream_lock);
    return ret;
}

static int wrap_open_input_stream(void *dev, int handle, uint32_t devices, void *config,
                                  void **stream_in, int flags, const char *address, int source) {
    int is_builtin = ((devices & AUDIO_DEVICE_BIT_IN) != 0) && ((devices & 0x00000087U) != 0);
    ALOGI("open_input_stream devices=0x%x source=%d is_builtin=%d", devices, source, is_builtin);
    if (is_builtin) {
        ql_set_streaming(1);
    }
    int ret = orig_open_input_stream(dev, handle, devices, config, stream_in, flags, address, source);
    pthread_mutex_lock(&g_stream_lock);
    if (ret == 0 && stream_in && *stream_in) {
        audio_stream_in_32_t *sin = (audio_stream_in_32_t *)(*stream_in);
        if (!orig_in_standby && sin->common.standby && sin->common.standby != wrap_in_standby) {
            orig_in_standby = sin->common.standby;
        }
        if (!orig_in_read && sin->read && sin->read != wrap_in_read) {
            orig_in_read = sin->read;
        }
        if (orig_in_standby) sin->common.standby = wrap_in_standby;
        if (orig_in_read)    sin->read = wrap_in_read;
        for (int i = 0; i < MAX_STREAMS; i++) {
            if (!g_streams[i].stream || g_streams[i].stream == *stream_in) {
                g_streams[i].stream = *stream_in;
                g_streams[i].is_builtin = is_builtin;
                g_streams[i].active = is_builtin ? 1 : 0;
                break;
            }
        }
    }
    update_streaming_from_table_locked();
    pthread_mutex_unlock(&g_stream_lock);
    return ret;
}

static void wrap_close_input_stream(void *dev, void *stream_in) {
    pthread_mutex_lock(&g_stream_lock);
    for (int i = 0; i < MAX_STREAMS; i++) {
        if (g_streams[i].stream == stream_in) {
            g_streams[i].stream = NULL;
            g_streams[i].active = 0;
            g_streams[i].is_builtin = 0;
        }
    }
    update_streaming_from_table_locked();
    pthread_mutex_unlock(&g_stream_lock);
    if (orig_close_input_stream) orig_close_input_stream(dev, stream_in);
}

static int load_orig_hal(void) {
    if (g_orig_hmi) return 0;
    g_orig_hal = dlopen(ORIG_HAL_PATH, RTLD_NOW);
    if (!g_orig_hal) {
        ALOGE("dlopen %s failed: %s", ORIG_HAL_PATH, dlerror());
        return -1;
    }
    g_orig_hmi = (hw_module_t *)dlsym(g_orig_hal, "HMI");
    if (!g_orig_hmi || !g_orig_hmi->methods || !g_orig_hmi->methods->open) {
        ALOGE("Invalid orig HMI");
        return -1;
    }
    return 0;
}

static int wrap_adev_open(const hw_module_t *module, const char *name, hw_device_t **device) {
    (void)module;
    if (load_orig_hal() != 0) return -19;
    ensure_ql_init_async();

    hw_device_t *real_dev = NULL;
    int ret = g_orig_hmi->methods->open(g_orig_hmi, name, &real_dev);
    if (ret != 0 || !real_dev) return ret;

    audio_hw_device_32_t *adev = (audio_hw_device_32_t *)real_dev;
    if (!orig_open_input_stream)  orig_open_input_stream  = adev->open_input_stream;
    if (!orig_close_input_stream) orig_close_input_stream = adev->close_input_stream;
    adev->open_input_stream  = wrap_open_input_stream;
    adev->close_input_stream = wrap_close_input_stream;

    *device = real_dev;
    ALOGI("wrap_adev_open OK (version=0x%x)", real_dev->version);
    return 0;
}

static struct hw_module_methods_t g_wrapper_methods = {
    .open = wrap_adev_open,
};

__attribute__((visibility("default")))
struct hw_module_t HMI = {
    .tag = (('H' << 24) | ('W' << 16) | ('M' << 8) | 'T'),
    .module_api_version = 0x0100,
    .hal_api_version = 0x0000,
    .id = "audio",
    .name = "MT8173 QuickLogic Audio HAL Wrapper",
    .author = "PortFix",
    .methods = &g_wrapper_methods,
};

__attribute__((visibility("default")))
void *createMTKAudioHardware(void) {
    if (load_orig_hal() != 0) return NULL;
    typedef void *(*fn_t)(void);
    fn_t f = (fn_t)dlsym(g_orig_hal, "createMTKAudioHardware");
    return f ? f() : NULL;
}

__attribute__((visibility("default")))
void *createAudioMTKHardware(void) {
    return createMTKAudioHardware();
}

__attribute__((visibility("default")))
void *pfuncGetAudioFtmByDL(void) {
    if (load_orig_hal() != 0) return NULL;
    typedef void *(*fn_t)(void);
    fn_t f = (fn_t)dlsym(g_orig_hal, "pfuncGetAudioFtmByDL");
    return f ? f() : NULL;
}
