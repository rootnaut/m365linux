/* libopenh264.so.7 for the snap's H.264 engine (ADR-0020): no codec inside, only a loader.
 *
 * The engine links the two OpenH264 calls below. This file forwards them to Cisco's own binary, which the
 * user downloads in Settings and the app names in M365LINUX_OPENH264 after checking its hash. Without it,
 * creating an encoder fails and the app also turns the engine's WebRTC H.264 off, so nothing asks for one.
 *
 * Loaded at start, before any thread: every engine process gets the codec from its environment.
 */
#include <dlfcn.h>
#include <stdlib.h>

typedef int (*create_fn)(void **);
typedef void (*destroy_fn)(void *);

static create_fn real_create;
static destroy_fn real_destroy;

__attribute__((constructor)) static void load_cisco_binary(void) {
    const char *path = getenv("M365LINUX_OPENH264");
    if (path == NULL || path[0] != '/')
        return; /* absolute paths only: never a library search */
    void *lib = dlopen(path, RTLD_NOW | RTLD_LOCAL);
    if (lib == NULL)
        return;
    create_fn c = (create_fn)dlsym(lib, "WelsCreateSVCEncoder");
    destroy_fn d = (destroy_fn)dlsym(lib, "WelsDestroySVCEncoder");
    if (c != NULL && d != NULL) {
        real_create = c;
        real_destroy = d;
    }
}

__attribute__((visibility("default"))) int WelsCreateSVCEncoder(void **encoder) {
    if (real_create == NULL) {
        *encoder = NULL;
        return 1;
    }
    return real_create(encoder);
}

__attribute__((visibility("default"))) void WelsDestroySVCEncoder(void *encoder) {
    if (real_destroy != NULL && encoder != NULL)
        real_destroy(encoder);
}
