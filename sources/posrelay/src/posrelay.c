/*
 * posrelay - single-client relay between ONE allow-listed Android app and the OEM POS daemon
 * (xc-posild, /dev/socket/posild) on the Clip Total 3 / Kozen K1352 running an AOSP 15 GSI.
 *
 * Why: xc-posild only serves peers whose uid is root/system/radio (SO_PEERCRED + getpwuid) and
 * only one client at a time. posrelay runs as uid system (started by init), is posild's only
 * client, and exposes /dev/socket/posrelay to apps. See ../README.md and
 * ../../pos_re/POSIL_PROTOCOL_v2.md.
 *
 * Behaviour (all decisions documented in README.md):
 *  - Listening socket: inherited from init ("socket posrelay stream 0666 system system",
 *    env ANDROID_SOCKET_posrelay, same contract as libcutils android_get_control_socket(),
 *    which is not part of the NDK), else it binds -s PATH itself (0666).
 *  - ONE app client at a time. Extra clients are accepted and closed immediately with a log
 *    line (no queueing: the app sees EOF at once instead of hanging).
 *  - Peer check (SO_PEERCRED): uid 0/1000 always; otherwise the exact uid of a package named in
 *    the allow file, resolved freshly from packages.list on every connect.
 *  - Per accepted client: connect to posild (non-blocking, retry 250 ms doubling to 4 s while the
 *    client stays connected), then proxy whole frames ([BE32 len][Parcel]) both ways. Bytes are
 *    passed through unchanged; only complete frames are ever forwarded, so posild never sees a
 *    partial frame from a dying client.
 *  - Client->daemon filtering: SP_POWER (cmd 2, ints [count, on, ...]) with on == 0 is dropped
 *    (a count >= 1 whose "on" int is missing also counts as 0: a short Parcel reads as 0) and the
 *    client gets a synthetic solicited reply shaped like the live daemon's void reply,
 *    [0][serial][3 REQUEST_NOT_SUPPORTED][4][0][0][0][0]. Everything else, including SP_POWER
 *    with count <= 0 (posild rejects that itself as "invalid command block") and SCREEN_STATE
 *    (cmd 4), is forwarded untouched.
 *  - On every SP_STATE_CHANGED -> 3 (READY) posrelay sends SCREEN_STATE [1,1] (cmd 4) itself,
 *    as the OEM client did on READY (it cancels posild's ~30 s go-to-sleep timer); the reply to
 *    that internal request is not forwarded (-W disables this).
 *  - nfc_mode (touch-panel/NFC coexistence, persist.sys.tp_nfc_compatible=8): "1" is written
 *    before PICCARD_OPEN (64) is forwarded; "0" 50 ms after the reply to PICCARD_CLOSE (68)
 *    (fallback 3 s after the close was forwarded), immediately on any session end.
 *  - PED deny-list (default on, -P disables): request ids 63, 86, 128-157, 241, 65528-65535 are
 *    never forwarded; the client gets the same synthetic error reply as for SP_POWER(0).
 *  - If the client vanishes while a reader is open (PICC 64->68, MSR 33->34, ICC 97/100->99),
 *    posrelay closes it itself with its own serials (as the OEM service did on binder death),
 *    waits up to 3 s for those replies (never forwarded), then closes posild.
 *  - Serials are never rewritten (fresh posild connection per client session). posrelay's own
 *    requests use the reserved range 0x7F000000 + cmd (0x7F000004 SCREEN_STATE, 0x7F000022
 *    MAGCARD_CLOSE, 0x7F000044 PICCARD_CLOSE, 0x7F000063 ICCARD_CLOSE); replies to them are
 *    never forwarded. An app serial in that range is logged as a warning.
 *  - nfc_mode writes are serialised on the single event loop: PICCARD_OPEN cancels a pending
 *    delayed "0" before it writes "1", and the delayed "0" only fires while PICC is closed.
 *  - Frames larger than -m (default 8192 = posild's own record_stream limit) or shorter than the
 *    minimum header are a protocol error: the session is torn down (both sockets closed).
 *  - When either side closes, the other is closed and posrelay returns to accept.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

#if defined(__ANDROID__) && !defined(POSRELAY_NO_LIBLOG)
#include <android/log.h>
#define HAVE_LIBLOG 1
#else
#define HAVE_LIBLOG 0
#endif

#define POSRELAY_VERSION "1.0"
#define TAG "posrelay"

/* android_LogPriority values (also used for the stderr prefix) */
enum { P_DEBUG = 3, P_INFO = 4, P_WARN = 5, P_ERROR = 6 };

/* POSIL command ids (pos_re/POSIL_PROTOCOL_v2.md) */
#define CMD_SP_POWER 2
#define CMD_PICC_OPEN 64
#define CMD_PICC_CLOSE 68
#define UNSOL_CONNECTED 4096
#define UNSOL_SP_STATE 4097
#define ERR_REQUEST_NOT_SUPPORTED 3
#define CMD_MASK 0x0FFFFFFFu

#define AID_ROOT 0
#define AID_SYSTEM 1000

#define MIN_C2D_PAYLOAD 8          /* int reqWord + int serial */
#define MIN_D2C_PAYLOAD 4          /* int type */
#define MAX_FRAME_LIMIT 65536
#define OUT_HIGH_WATER 32768       /* stop reading the source side above this much queued output */
#define BACKOFF_MIN_MS 250
#define BACKOFF_MAX_MS 4000
#define NFC_OFF_DELAY_MS 50        /* OEM: startTimer(50L, "0") after PICCARD_CLOSE */
#define NFC_OFF_FALLBACK_MS 3000   /* no reply to PICCARD_CLOSE -> switch the TP back anyway */
#define DRAIN_TIMEOUT_MS 3000      /* wait for our own reader-close replies after a client drop */
#define SILENT_WARN_MS 15000       /* connected to posild but nothing received */
/* posrelay's own requests: reserved serial range 0x7F000000 + cmd, never used by the app */
#define SERIAL_RESERVED_BASE 0x7F000000
#define INTERNAL_SERIAL (SERIAL_RESERVED_BASE + 68)   /* PICCARD_CLOSE */
#define SER_MAG_CLOSE (SERIAL_RESERVED_BASE + 34)     /* MAGCARD_CLOSE */
#define SER_ICC_CLOSE (SERIAL_RESERVED_BASE + 99)     /* ICCARD_CLOSE */
#define CMD_MAG_OPEN 33
#define CMD_MAG_CLOSE 34
#define CMD_ICC_OPEN 97
#define CMD_ICC_CLOSE 99
#define CMD_ICC_SELECT_SLOT 100
#define SCREEN_SERIAL (SERIAL_RESERVED_BASE + 4)     /* SCREEN_STATE [1,1] */
#define CMD_SCREEN_STATE 4
#define SP_STATE_READY 3
#define MAX_ALLOW 64

static struct {
    const char *sock_name;
    const char *listen_path;
    const char *posild_path;
    const char *allow_path;
    const char *pkglist_path;
    const char *nfc_path;   /* NULL = disabled */
    uint32_t max_frame;
    int verbose;
    int log_stderr;
    int picc_close_on_drop;
    int screen_on_ready;
    int deny_ped;
} cfg = {
    .sock_name = "posrelay",
    .listen_path = "/dev/socket/posrelay",
    .posild_path = "/dev/socket/posild",
    .allow_path = "/system/etc/posrelay.allow",
    .pkglist_path = "/data/system/packages.list",
    .nfc_path = "/sys/devices/platform/11007000.i2c/i2c-0/0-003c/omnivision_tcm.0/nfc_mode",
    .max_frame = 8192,
    .verbose = 0,
    .log_stderr = 0,
    .picc_close_on_drop = 1,
    .screen_on_ready = 1,
    .deny_ped = 1,
};

static volatile sig_atomic_t g_stop;

/* ------------------------------------------------------------------ logging */
static void logmsg(int prio, const char *fmt, ...) __attribute__((format(printf, 2, 3)));
static void logmsg(int prio, const char *fmt, ...)
{
    char buf[768];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(buf, sizeof buf, fmt, ap);
    va_end(ap);
#if HAVE_LIBLOG
    __android_log_print(prio, TAG, "%s", buf);
#endif
    if (cfg.log_stderr || !HAVE_LIBLOG) {
        struct timespec ts;
        clock_gettime(CLOCK_REALTIME, &ts);
        static const char pc[] = "??VDIWEF";
        fprintf(stderr, "%ld.%03ld %s %c: %s\n", (long)ts.tv_sec, ts.tv_nsec / 1000000L, TAG,
                (prio >= 0 && prio < 8) ? pc[prio] : '?', buf);
        fflush(stderr);
    }
}
#define LOGD(...) do { if (cfg.verbose) logmsg(P_DEBUG, __VA_ARGS__); } while (0)
#define LOGI(...) logmsg(P_INFO, __VA_ARGS__)
#define LOGW(...) logmsg(P_WARN, __VA_ARGS__)
#define LOGE(...) logmsg(P_ERROR, __VA_ARGS__)

static int64_t now_ms(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (int64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

static uint32_t rd_be32(const uint8_t *p) { return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | p[3]; }
static int32_t rd_le32(const uint8_t *p) { return (int32_t)((uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24)); }
static void wr_be32(uint8_t *p, uint32_t v) { p[0] = v >> 24; p[1] = v >> 16; p[2] = v >> 8; p[3] = v; }
static void wr_le32(uint8_t *p, int32_t sv) { uint32_t v = (uint32_t)sv; p[0] = v; p[1] = v >> 8; p[2] = v >> 16; p[3] = v >> 24; }

/* ------------------------------------------------------------------ buffers */
struct obuf { uint8_t *d; size_t head, tail, cap; };
struct ibuf { uint8_t *d; size_t len, cap; };

static int obuf_len(const struct obuf *b) { return (int)(b->tail - b->head); }
static void obuf_reset(struct obuf *b) { b->head = b->tail = 0; }
static int obuf_append(struct obuf *b, const uint8_t *p, size_t n)
{
    if (b->tail + n > b->cap && b->head > 0) {
        memmove(b->d, b->d + b->head, b->tail - b->head);
        b->tail -= b->head;
        b->head = 0;
    }
    if (b->tail + n > b->cap) return -1;   /* cannot happen with the high-water gating */
    memcpy(b->d + b->tail, p, n);
    b->tail += n;
    return 0;
}
/* returns 0 ok/would-block, -1 fatal error */
static int obuf_flush(struct obuf *b, int fd)
{
    while (b->head < b->tail) {
        ssize_t w = send(fd, b->d + b->head, b->tail - b->head, MSG_NOSIGNAL | MSG_DONTWAIT);
        if (w > 0) { b->head += (size_t)w; continue; }
        if (w < 0 && errno == EINTR) continue;
        if (w < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) return 0;
        return -1;
    }
    b->head = b->tail = 0;
    return 0;
}

/* ------------------------------------------------------------------ session */
enum state { ST_IDLE, ST_CONNECTING, ST_PROXY, ST_DRAIN };
static const char *st_name(enum state s)
{
    switch (s) { case ST_IDLE: return "idle"; case ST_CONNECTING: return "connecting"; case ST_PROXY: return "proxy"; case ST_DRAIN: return "drain"; }
    return "?";
}

struct session {
    enum state st;
    int cfd, dfd;
    uid_t uid;
    pid_t pid;
    char who[160];
    struct ibuf cin, din;          /* partial frames from client / daemon */
    struct obuf to_client, to_daemon;
    int64_t t_accept, t_connected, next_connect, deadline_drain;
    int backoff, attempts, got_daemon_bytes, warned_silent;
    /* nfc_mode / PICC tracking */
    int nfc_on, picc_open, mag_open, icc_open, close_pending;
    unsigned drain_mask;           /* internal reader-close replies still awaited (bits 0..2) */
    int32_t close_serial;
    int64_t nfc_off_at;            /* 0 = not armed */
    int screen_pending;            /* internal SCREEN_STATE requests awaiting a reply */
    int warned_serial;
    unsigned long n_c2d, n_d2c, n_blocked;
};

static struct session S;
static int g_listen_fd = -1;

/* ------------------------------------------------------------------ nfc_mode */
static void nfc_write(int on, const char *why)
{
    if (!cfg.nfc_path) return;
    int fd = open(cfg.nfc_path, O_WRONLY | O_TRUNC | O_CLOEXEC | O_NOCTTY);
    if (fd < 0) {
        LOGE("nfc_mode: open %s failed: %s (wanted %d, %s)", cfg.nfc_path, strerror(errno), on, why);
        return;
    }
    const char c = on ? '1' : '0';
    ssize_t w;
    do { w = write(fd, &c, 1); } while (w < 0 && errno == EINTR);
    if (w != 1) LOGE("nfc_mode: write '%c' to %s failed: %s (%s)", c, cfg.nfc_path, w < 0 ? strerror(errno) : "short write", why);
    else LOGI("nfc_mode <- %c (%s)", c, why);
    close(fd);
    S.nfc_on = on;
}

/* ------------------------------------------------------------------ allow list */
static int valid_pkg(const char *s)
{
    size_t n = strlen(s);
    if (n == 0 || n > 255) return 0;
    for (; *s; s++)
        if (!((*s >= 'a' && *s <= 'z') || (*s >= 'A' && *s <= 'Z') || (*s >= '0' && *s <= '9') || *s == '.' || *s == '_')) return 0;
    return 1;
}

/* Is uid allowed? 1 yes (who filled), 0 no. Reads both files fresh every time. */
static int uid_allowed(uid_t uid, char *who, size_t whosz)
{
    if (uid == AID_ROOT) { snprintf(who, whosz, "root"); return 1; }
    if (uid == AID_SYSTEM) { snprintf(who, whosz, "system"); return 1; }

    char allow[MAX_ALLOW][256];
    int nallow = 0, any = 0;   /* any: a line "*" = every installed app (lab images only) */
    FILE *f = fopen(cfg.allow_path, "re");
    if (!f) {
        LOGW("allow file %s: %s", cfg.allow_path, strerror(errno));
        return 0;
    }
    char line[4096];
    while (fgets(line, sizeof line, f)) {
        if (!strchr(line, '\n') && !feof(f)) { int ch; while ((ch = fgetc(f)) != EOF && ch != '\n') {} continue; }
        char *h = strchr(line, '#'); if (h) *h = 0;
        char *p = line; while (*p == ' ' || *p == '\t') p++;
        char *e = p + strlen(p); while (e > p && (e[-1] == '\n' || e[-1] == '\r' || e[-1] == ' ' || e[-1] == '\t')) *--e = 0;
        if (!*p) continue;
        if (strcmp(p, "*") == 0) { any = 1; continue; }
        if (!valid_pkg(p)) { LOGW("allow file: ignoring invalid entry '%.64s'", p); continue; }
        if (nallow < MAX_ALLOW) { snprintf(allow[nallow], sizeof allow[0], "%s", p); nallow++; }
    }
    fclose(f);
    if (nallow == 0 && !any) return 0;

    f = fopen(cfg.pkglist_path, "re");
    if (!f) {
        LOGW("packages list %s: %s", cfg.pkglist_path, strerror(errno));
        return 0;
    }
    int ok = 0;
    while (!ok && fgets(line, sizeof line, f)) {
        if (!strchr(line, '\n') && !feof(f)) { int ch; while ((ch = fgetc(f)) != EOF && ch != '\n') {} continue; }
        /* format: pkg uid debuggable datadir seinfo gids [...] */
        char *save = NULL;
        char *pkg = strtok_r(line, " \t\r\n", &save);
        char *us = pkg ? strtok_r(NULL, " \t\r\n", &save) : NULL;
        if (!pkg || !us) continue;
        char *end; errno = 0;
        unsigned long pu = strtoul(us, &end, 10);
        if (errno || *end || pu > UINT32_MAX) continue;
        if ((uid_t)pu != uid) continue;
        /* "*" admits app uids only (AID_APP_START..AID_APP_END), never shell, radio or other system uids */
        if (any && uid >= 10000 && uid <= 19999) { snprintf(who, whosz, "%s", pkg); ok = 1; break; }
        for (int i = 0; i < nallow; i++) {
            if (strcmp(pkg, allow[i]) == 0) { snprintf(who, whosz, "%s", pkg); ok = 1; break; }
        }
    }
    fclose(f);
    return ok;
}

/* ------------------------------------------------------------------ sockets */
static int set_nonblock(int fd)
{
    int fl = fcntl(fd, F_GETFL);
    return (fl < 0 || fcntl(fd, F_SETFL, fl | O_NONBLOCK) < 0) ? -1 : 0;
}

/* Same contract as libcutils android_get_control_socket(): init passes the fd of the socket it
 * created for "socket <name> ..." in env ANDROID_SOCKET_<name>. */
static int get_control_socket(const char *name)
{
    char key[64];
    snprintf(key, sizeof key, "ANDROID_SOCKET_%s", name);
    const char *v = getenv(key);
    if (!v) return -1;
    char *end; errno = 0;
    long fd = strtol(v, &end, 10);
    if (errno || *end || fd < 0 || fd > INT_MAX) { LOGW("%s=%s is not an fd", key, v); return -1; }
    struct sockaddr_un a; socklen_t al = sizeof a;
    memset(&a, 0, sizeof a);
    int type = 0; socklen_t tl = sizeof type;
    if (getsockname((int)fd, (struct sockaddr *)&a, &al) < 0 || a.sun_family != AF_UNIX ||
        getsockopt((int)fd, SOL_SOCKET, SO_TYPE, &type, &tl) < 0 || type != SOCK_STREAM) {
        LOGW("%s=%ld is not a unix stream socket", key, fd);
        return -1;
    }
    char expect[sizeof a.sun_path];
    snprintf(expect, sizeof expect, "/dev/socket/%s", name);
    if (strncmp(a.sun_path, expect, sizeof a.sun_path) != 0)
        LOGW("control socket fd %ld is bound to '%s', not '%s' (test setup?)", fd, a.sun_path, expect);
    fcntl((int)fd, F_SETFD, FD_CLOEXEC);
    LOGI("using init control socket %s (fd %ld, %s)", name, fd, a.sun_path);
    return (int)fd;
}

static int bind_own_socket(const char *path)
{
    struct sockaddr_un a;
    if (strlen(path) >= sizeof a.sun_path) { LOGE("socket path too long: %s", path); return -1; }
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (fd < 0) { LOGE("socket: %s", strerror(errno)); return -1; }
    memset(&a, 0, sizeof a);
    a.sun_family = AF_UNIX;
    snprintf(a.sun_path, sizeof a.sun_path, "%s", path);
    struct stat st;
    if (lstat(path, &st) == 0 && S_ISSOCK(st.st_mode)) unlink(path);   /* stale socket only */
    if (bind(fd, (struct sockaddr *)&a, sizeof a) < 0) { LOGE("bind %s: %s", path, strerror(errno)); close(fd); return -1; }
    if (chmod(path, 0666) < 0) LOGW("chmod 0666 %s: %s", path, strerror(errno));
    LOGI("bound own listening socket %s (no init control socket)", path);
    return fd;
}

static int connect_posild(void)
{
    struct sockaddr_un a;
    memset(&a, 0, sizeof a);
    a.sun_family = AF_UNIX;
    snprintf(a.sun_path, sizeof a.sun_path, "%s", cfg.posild_path);
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    if (fd < 0) return -1;
    if (connect(fd, (struct sockaddr *)&a, sizeof a) < 0) {
        int e = errno;
        close(fd);
        errno = e;
        return -1;
    }
    return fd;
}

/* ------------------------------------------------------------------ teardown */
static void close_fd(int *fd) { if (*fd >= 0) { close(*fd); *fd = -1; } }

static void session_reset(void)
{
    close_fd(&S.cfd);
    close_fd(&S.dfd);
    if (S.nfc_on) nfc_write(0, "session end");
    S.cin.len = S.din.len = 0;
    obuf_reset(&S.to_client);
    obuf_reset(&S.to_daemon);
    S.st = ST_IDLE;
    S.picc_open = S.mag_open = S.icc_open = S.close_pending = 0;
    S.drain_mask = 0;
    S.nfc_off_at = 0;
    S.deadline_drain = 0;
    S.screen_pending = 0;
}

static void session_end(const char *reason)
{
    LOGI("session end (%s): uid %d pid %d (%s), %s, frames c->d %lu d->c %lu blocked %lu, %.1f s",
         reason, (int)S.uid, (int)S.pid, S.who, st_name(S.st), S.n_c2d, S.n_d2c, S.n_blocked,
         (now_ms() - S.t_accept) / 1000.0);
    session_reset();
}

/* Client went away (EOF, error or protocol violation). Complete requests it already sent are
 * still handed to posild; readers it left open are closed on its behalf (OEM
 * PosPiccCardReaderImpl etc. did the same on binder death) before posild is released. */
static int queue_internal(int32_t cmd, int32_t serial)
{
    uint8_t fr[12];
    wr_be32(fr, 8);
    wr_le32(fr + 4, cmd);
    wr_le32(fr + 8, serial);
    return obuf_append(&S.to_daemon, fr, sizeof fr);
}

static void client_gone(const char *reason)
{
    close_fd(&S.cfd);
    obuf_reset(&S.to_client);
    if (S.st == ST_PROXY && S.dfd >= 0) {
        if (cfg.picc_close_on_drop && (S.picc_open || S.mag_open || S.icc_open)) {
            S.drain_mask = 0;
            if (S.picc_open && queue_internal(CMD_PICC_CLOSE, INTERNAL_SERIAL) == 0) S.drain_mask |= 1;
            if (S.mag_open && queue_internal(CMD_MAG_CLOSE, SER_MAG_CLOSE) == 0) S.drain_mask |= 2;
            if (S.icc_open && queue_internal(CMD_ICC_CLOSE, SER_ICC_CLOSE) == 0) S.drain_mask |= 4;
            if (S.drain_mask) {
                S.st = ST_DRAIN;
                S.deadline_drain = now_ms() + DRAIN_TIMEOUT_MS;
                LOGI("client gone (%s) with readers open:%s%s%s; closing them before releasing posild",
                     reason, (S.drain_mask & 1) ? " PICC(68)" : "", (S.drain_mask & 2) ? " MSR(34)" : "",
                     (S.drain_mask & 4) ? " ICC(99)" : "");
                return;
            }
        }
        obuf_flush(&S.to_daemon, S.dfd);   /* best effort, non-blocking */
    }
    session_end(reason);
}

/* ------------------------------------------------------------------ frame handling */
/* Same shape as a void reply from the live daemon: [0][serial][error][4][0][0][0][0]. */
static int send_synthetic_reply(int32_t serial, int32_t error)
{
    uint8_t fr[4 + 32];
    memset(fr, 0, sizeof fr);
    wr_be32(fr, 32);
    wr_le32(fr + 4, 0);        /* type = solicited */
    wr_le32(fr + 8, serial);
    wr_le32(fr + 12, error);
    wr_le32(fr + 16, 4);       /* ints count 4, all 0 */
    return obuf_append(&S.to_client, fr, sizeof fr);
}

/* PED / key / PIN command ids (docs workstream): never needed by the POS test app. 65528-65535
 * includes 0xFFFA, listed in POSIL_PROTOCOL_v2 section 7 next to the PICC emulation commands. */
static int is_ped_cmd(uint32_t cmd)
{
    return cmd == 63 || cmd == 86 || (cmd >= 128 && cmd <= 157) || cmd == 241 || (cmd >= 65528 && cmd <= 65535);
}

/* returns 0 ok, -1 protocol error */
static int handle_client_frame(const uint8_t *fr, uint32_t plen)
{
    const uint8_t *p = fr + 4;
    uint32_t word = (uint32_t)rd_le32(p);
    int32_t serial = rd_le32(p + 4);
    uint32_t cmd = word & CMD_MASK;
    S.n_c2d++;
    LOGD("c->d cmd %u sp %u serial %d len %u", cmd, word >> 28, serial, plen);
    if (serial >= SERIAL_RESERVED_BASE && serial < SERIAL_RESERVED_BASE + 0x10000 && !S.warned_serial) {
        S.warned_serial = 1;
        LOGW("client uses serial 0x%08x from posrelay's reserved range 0x7F000000-0x7F00FFFF; "
             "a reply could be mistaken for one of posrelay's own", (unsigned)serial);
    }

    if (cfg.deny_ped && is_ped_cmd(cmd)) {
        S.n_blocked++;
        LOGW("blocked PED command %u serial %d from uid %d (deny-list): replying error %d",
             cmd, serial, (int)S.uid, ERR_REQUEST_NOT_SUPPORTED);
        return send_synthetic_reply(serial, ERR_REQUEST_NOT_SUPPORTED);
    }
    switch (cmd) {
    case CMD_SP_POWER: {
        /* ints [count, on, ...]. Missing ints read as 0 (android::Parcel::readInt32 past the end),
         * so "count >= 1 and on absent" is treated as on == 0. count <= 0 is forwarded: posild
         * rejects it itself ("invalid command block"). */
        int32_t count = plen >= 12 ? rd_le32(p + 8) : 0;
        int32_t on = plen >= 16 ? rd_le32(p + 12) : 0;
        if (count >= 1 && on == 0) {
            S.n_blocked++;
            LOGW("blocked SP_POWER(on=0) (count %d, len %u) serial %d from uid %d: replying error %d",
                 (int)count, plen, serial, (int)S.uid, ERR_REQUEST_NOT_SUPPORTED);
            return send_synthetic_reply(serial, ERR_REQUEST_NOT_SUPPORTED);
        }
        break;
    }
    case CMD_PICC_OPEN:
        S.close_pending = 0;
        S.nfc_off_at = 0;
        nfc_write(1, "before PICCARD_OPEN");
        S.picc_open = 1;
        break;
    case CMD_MAG_OPEN: S.mag_open = 1; break;
    case CMD_MAG_CLOSE: S.mag_open = 0; break;
    case CMD_ICC_SELECT_SLOT:
    case CMD_ICC_OPEN: S.icc_open = 1; break;
    case CMD_ICC_CLOSE: S.icc_open = 0; break;
    case CMD_PICC_CLOSE:
        S.picc_open = 0;
        if (S.nfc_on) {
            S.close_pending = 1;
            S.close_serial = serial;
            S.nfc_off_at = now_ms() + NFC_OFF_FALLBACK_MS;
        }
        break;
    default:
        break;
    }
    return obuf_append(&S.to_daemon, fr, 4 + plen);
}

static void send_screen_state_on(void)
{
    uint8_t fr[4 + 16];
    wr_be32(fr, 16);
    wr_le32(fr + 4, CMD_SCREEN_STATE);
    wr_le32(fr + 8, SCREEN_SERIAL);
    wr_le32(fr + 12, 1);
    wr_le32(fr + 16, 1);
    if (obuf_append(&S.to_daemon, fr, sizeof fr) == 0) {
        S.screen_pending++;
        LOGI("SP READY: sending SCREEN_STATE [1,1] (serial 0x%08x)", (unsigned)SCREEN_SERIAL);
    } else {
        LOGW("SP READY: queue full, SCREEN_STATE not sent");
    }
}

static int handle_daemon_frame(const uint8_t *fr, uint32_t plen)
{
    const uint8_t *p = fr + 4;
    int32_t type = rd_le32(p);
    int ready = 0;
    S.n_d2c++;
    if (type == 0 && plen >= 12) {
        int32_t serial = rd_le32(p + 4), err = rd_le32(p + 8);
        LOGD("d->c reply serial %d error %d len %u", serial, err, plen);
        if (S.screen_pending > 0 && serial == SCREEN_SERIAL) {
            S.screen_pending--;
            LOGI("posild answered our SCREEN_STATE (error %d); not forwarded", err);
            return 0;
        }
        if (S.close_pending && serial == S.close_serial) {
            int64_t t = now_ms() + NFC_OFF_DELAY_MS;
            if (S.nfc_off_at == 0 || t < S.nfc_off_at) S.nfc_off_at = t;
        }
        if (S.st == ST_DRAIN) {
            unsigned bit = serial == INTERNAL_SERIAL ? 1u : serial == SER_MAG_CLOSE ? 2u : serial == SER_ICC_CLOSE ? 4u : 0u;
            if (bit & S.drain_mask) {
                S.drain_mask &= ~bit;
                LOGI("posild answered our %s (error %d)", bit == 1 ? "PICCARD_CLOSE" : bit == 2 ? "MAGCARD_CLOSE" : "ICCARD_CLOSE", err);
                if (!S.drain_mask) S.deadline_drain = now_ms();   /* all answered: finish now */
            }
        }
    } else if (type == 1 && plen >= 8) {
        uint32_t id = (uint32_t)rd_le32(p + 4) & CMD_MASK;
        if (id == UNSOL_SP_STATE && plen >= 12) {
            int32_t st = rd_le32(p + 8);
            LOGI("posild: SP state %d", st);
            ready = st == SP_STATE_READY;
        }
        else if (id == UNSOL_CONNECTED && plen >= 16) LOGI("posild: connected, POSIL version %d", rd_le32(p + 12));
        else LOGD("d->c unsol %u len %u", id, plen);
    }
    if (S.st != ST_PROXY) return 0;
    if (obuf_append(&S.to_client, fr, 4 + plen) < 0) return -1;
    if (ready && cfg.screen_on_ready) send_screen_state_on();   /* after the event is queued */
    return 0;
}

/* Backpressure: the client is read only while both queues it can grow (requests to posild and
 * synthetic replies to itself) are below the high-water mark; posild only while the queue to the
 * client is (in DRAIN nothing is forwarded). One recv adds at most 4+max_frame bytes, so a queue
 * never exceeds OUT_HIGH_WATER + 2*(4+max_frame) = its capacity. */
static int can_read(int from_client)
{
    if (from_client) return obuf_len(&S.to_daemon) <= OUT_HIGH_WATER && obuf_len(&S.to_client) <= OUT_HIGH_WATER;
    return S.st == ST_DRAIN || obuf_len(&S.to_client) <= OUT_HIGH_WATER;
}

/* Read from fd into ib and dispatch complete frames. Returns 1 ok, 0 EOF, -1 error/protocol. */
static int pump_in(int fd, struct ibuf *ib, int from_client)
{
    while (can_read(from_client)) {
        ssize_t r = recv(fd, ib->d + ib->len, ib->cap - ib->len, MSG_DONTWAIT);
        if (r == 0) return 0;
        if (r < 0) {
            if (errno == EINTR) continue;
            if (errno == EAGAIN || errno == EWOULDBLOCK) return 1;
            LOGW("recv from %s: %s", from_client ? "client" : "posild", strerror(errno));
            return -1;
        }
        ib->len += (size_t)r;
        if (!from_client) S.got_daemon_bytes = 1;
        size_t off = 0;
        while (ib->len - off >= 4) {
            uint32_t plen = rd_be32(ib->d + off);
            uint32_t minp = from_client ? MIN_C2D_PAYLOAD : MIN_D2C_PAYLOAD;
            if (plen > cfg.max_frame || plen < minp) {
                LOGE("protocol error from %s: frame length %u (allowed %u..%u)", from_client ? "client" : "posild",
                     plen, minp, cfg.max_frame);
                return -1;
            }
            if (ib->len - off < 4 + (size_t)plen) break;
            int k = from_client ? handle_client_frame(ib->d + off, plen) : handle_daemon_frame(ib->d + off, plen);
            if (k < 0) { LOGE("internal: output queue full"); return -1; }
            off += 4 + plen;
        }
        if (off) { memmove(ib->d, ib->d + off, ib->len - off); ib->len -= off; }
        /* ib now holds less than one complete frame, and cap = 4 + max_frame, so there is room */
    }
    return 1;
}

/* ------------------------------------------------------------------ accept */
static void on_accept(void)
{
    int fd = accept4(g_listen_fd, NULL, NULL, SOCK_CLOEXEC | SOCK_NONBLOCK);
    if (fd < 0) {
        if (errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR) {
            LOGE("accept: %s", strerror(errno));
            if (errno == EMFILE || errno == ENFILE || errno == ENOBUFS || errno == ENOMEM) usleep(100 * 1000);
        }
        return;
    }
    struct ucred cr;
    socklen_t cl = sizeof cr;
    if (getsockopt(fd, SOL_SOCKET, SO_PEERCRED, &cr, &cl) < 0) {
        LOGE("SO_PEERCRED: %s; closing", strerror(errno));
        close(fd);
        return;
    }
    if (S.st != ST_IDLE) {
        LOGW("busy: rejecting uid %d pid %d (active client uid %d pid %d %s, state %s)",
             (int)cr.uid, (int)cr.pid, (int)S.uid, (int)S.pid, S.who, st_name(S.st));
        close(fd);
        return;
    }
    char who[160];
    if (!uid_allowed(cr.uid, who, sizeof who)) {
        LOGW("rejecting uid %d pid %d: not root/system and not an allow-listed package (%s, %s)",
             (int)cr.uid, (int)cr.pid, cfg.allow_path, cfg.pkglist_path);
        close(fd);
        return;
    }
    memset(&S.who, 0, sizeof S.who);
    snprintf(S.who, sizeof S.who, "%s", who);
    S.cfd = fd;
    S.uid = cr.uid;
    S.pid = cr.pid;
    S.st = ST_CONNECTING;
    S.t_accept = now_ms();
    S.next_connect = S.t_accept;
    S.backoff = BACKOFF_MIN_MS;
    S.attempts = 0;
    S.got_daemon_bytes = S.warned_silent = S.warned_serial = 0;
    S.n_c2d = S.n_d2c = S.n_blocked = 0;
    LOGI("client uid %d pid %d (%s) accepted", (int)cr.uid, (int)cr.pid, who);
}

static void try_connect_posild(void)
{
    int fd = connect_posild();
    int64_t t = now_ms();
    if (fd < 0) {
        int e = errno;
        S.attempts++;
        if (S.attempts == 1 || (S.attempts & (S.attempts - 1)) == 0)
            LOGW("connect %s failed (%s), attempt %d, retrying in %d ms", cfg.posild_path, strerror(e), S.attempts, S.backoff);
        S.next_connect = t + S.backoff;
        S.backoff = S.backoff * 2 > BACKOFF_MAX_MS ? BACKOFF_MAX_MS : S.backoff * 2;
        return;
    }
    S.dfd = fd;
    S.st = ST_PROXY;
    S.t_connected = t;
    LOGI("connected to %s after %d failed attempt(s), proxying for uid %d (%s)", cfg.posild_path, S.attempts, (int)S.uid, S.who);
}

/* ------------------------------------------------------------------ main loop */
static void on_signal(int sig) { (void)sig; g_stop = 1; }

static void usage(const char *argv0)
{
    fprintf(stderr,
            "posrelay %s - relay between one allow-listed app and xc-posild\n"
            "usage: %s [options]\n"
            "  -S NAME   init control socket name (env ANDROID_SOCKET_NAME)   [%s]\n"
            "  -s PATH   socket to bind if init did not pass one                [%s]\n"
            "  -d PATH   posild socket                                          [%s]\n"
            "  -a PATH   allow file (one package per line)                      [%s]\n"
            "  -p PATH   packages.list                                          [%s]\n"
            "  -n PATH   nfc_mode node, or 'none'                               [%s]\n"
            "  -m BYTES  max frame payload (both directions)                    [%u]\n"
            "  -k        do not close readers (PICC/MSR/ICC) left open by a client that drops\n"
            "  -P        disable the PED deny-list (63, 86, 128-157, 241, 65528-65535)\n"
            "  -W        do not send SCREEN_STATE [1,1] when the SP becomes READY\n"
            "  -v        verbose (log every frame)\n"
            "  -e        also log to stderr\n",
            POSRELAY_VERSION, argv0, cfg.sock_name, cfg.listen_path, cfg.posild_path, cfg.allow_path,
            cfg.pkglist_path, cfg.nfc_path, cfg.max_frame);
}

int main(int argc, char **argv)
{
    int opt;
    while ((opt = getopt(argc, argv, "S:s:d:a:p:n:m:kPWveh")) != -1) {
        switch (opt) {
        case 'S': cfg.sock_name = optarg; break;
        case 's': cfg.listen_path = optarg; break;
        case 'd': cfg.posild_path = optarg; break;
        case 'a': cfg.allow_path = optarg; break;
        case 'p': cfg.pkglist_path = optarg; break;
        case 'n': cfg.nfc_path = strcmp(optarg, "none") == 0 ? NULL : optarg; break;
        case 'm': {
            char *end; errno = 0;
            unsigned long m = strtoul(optarg, &end, 0);
            if (errno || *end || m < 64 || m > MAX_FRAME_LIMIT) { fprintf(stderr, "bad -m %s (64..%d)\n", optarg, MAX_FRAME_LIMIT); return 2; }
            cfg.max_frame = (uint32_t)m;
            break;
        }
        case 'k': cfg.picc_close_on_drop = 0; break;
        case 'W': cfg.screen_on_ready = 0; break;
        case 'P': cfg.deny_ped = 0; break;
        case 'v': cfg.verbose = 1; break;
        case 'e': cfg.log_stderr = 1; break;
        default: usage(argv[0]); return opt == 'h' ? 0 : 2;
        }
    }
    if (optind != argc) { usage(argv[0]); return 2; }

    struct sigaction sa;
    memset(&sa, 0, sizeof sa);
    sa.sa_handler = SIG_IGN;
    sigaction(SIGPIPE, &sa, NULL);
    sa.sa_handler = on_signal;   /* no SA_RESTART: poll() returns EINTR */
    sigaction(SIGTERM, &sa, NULL);
    sigaction(SIGINT, &sa, NULL);

    size_t icap = 4 + (size_t)cfg.max_frame;
    size_t ocap = OUT_HIGH_WATER + 2 * icap + 64;
    S.cin.d = malloc(icap); S.cin.cap = icap;
    S.din.d = malloc(icap); S.din.cap = icap;
    S.to_client.d = malloc(ocap); S.to_client.cap = ocap;
    S.to_daemon.d = malloc(ocap); S.to_daemon.cap = ocap;
    if (!S.cin.d || !S.din.d || !S.to_client.d || !S.to_daemon.d) { LOGE("out of memory"); return 1; }
    S.cfd = S.dfd = -1;
    S.st = ST_IDLE;

    LOGI("posrelay %s starting: uid %d, posild %s, allow %s, packages %s, nfc_mode %s, max frame %u, "
         "PED deny-list %s, reader close on drop %s, SCREEN_STATE on READY %s",
         POSRELAY_VERSION, (int)getuid(), cfg.posild_path, cfg.allow_path, cfg.pkglist_path,
         cfg.nfc_path ? cfg.nfc_path : "(disabled)", cfg.max_frame, cfg.deny_ped ? "on" : "off",
         cfg.picc_close_on_drop ? "on" : "off", cfg.screen_on_ready ? "on" : "off");

    g_listen_fd = get_control_socket(cfg.sock_name);
    if (g_listen_fd < 0) g_listen_fd = bind_own_socket(cfg.listen_path);
    if (g_listen_fd < 0) return 1;
    if (set_nonblock(g_listen_fd) < 0 || listen(g_listen_fd, 4) < 0) {
        LOGE("listen: %s", strerror(errno));
        return 1;
    }

    while (!g_stop) {
        struct pollfd pfd[3];
        int n = 0, i_l = -1, i_c = -1, i_d = -1;
        int64_t t = now_ms();
        int64_t wake = -1;
#define WAKE_AT(x) do { int64_t _x = (x); if (wake < 0 || _x < wake) wake = _x; } while (0)

        pfd[n] = (struct pollfd){ .fd = g_listen_fd, .events = POLLIN }; i_l = n++;
        if (S.cfd >= 0) {
            short ev = 0;
            if (S.st == ST_CONNECTING) ev = POLLRDHUP;   /* only watch for hang-up until posild is up */
            else if (S.st == ST_PROXY && can_read(1)) ev = POLLIN | POLLRDHUP;
            if (obuf_len(&S.to_client)) ev |= POLLOUT;
            pfd[n] = (struct pollfd){ .fd = S.cfd, .events = ev }; i_c = n++;
        }
        if (S.dfd >= 0) {
            short ev = can_read(0) ? POLLIN : 0;
            if (obuf_len(&S.to_daemon)) ev |= POLLOUT;
            pfd[n] = (struct pollfd){ .fd = S.dfd, .events = ev }; i_d = n++;
        }
        if (S.st == ST_CONNECTING) WAKE_AT(S.next_connect);
        if (S.st == ST_DRAIN) WAKE_AT(S.deadline_drain);
        if (S.nfc_off_at) WAKE_AT(S.nfc_off_at);
        if (S.st == ST_PROXY && !S.got_daemon_bytes && !S.warned_silent) WAKE_AT(S.t_connected + SILENT_WARN_MS);
        int timeout = wake < 0 ? -1 : (wake <= t ? 0 : (int)(wake - t > INT_MAX ? INT_MAX : wake - t));

        int r = poll(pfd, (nfds_t)n, timeout);
        if (r < 0) {
            if (errno == EINTR) continue;
            LOGE("poll: %s", strerror(errno));
            break;
        }
        t = now_ms();

        /* --- daemon side first, so its EOF is noticed before we queue more for it */
        if (i_d >= 0 && S.dfd >= 0 && pfd[i_d].revents) {
            short re = pfd[i_d].revents;
            int dead = 0;
            if (re & (POLLIN | POLLHUP | POLLERR)) {
                int k = can_read(0) ? pump_in(S.dfd, &S.din, 0) : 0;   /* hang-up while blocked = gone */
                if (k <= 0) dead = k == 0 ? 1 : 2;
            }
            if (!dead && (re & POLLOUT) && obuf_flush(&S.to_daemon, S.dfd) < 0) dead = 2;
            if (dead) {
                if (S.st == ST_PROXY && S.cfd >= 0) obuf_flush(&S.to_client, S.cfd);   /* best effort */
                session_end(dead == 1 ? "posild closed the connection" : "posild I/O or protocol error");
                continue;
            }
        }
        /* --- client side */
        if (i_c >= 0 && S.cfd >= 0 && pfd[i_c].revents) {
            short re = pfd[i_c].revents;
            if (S.st == ST_CONNECTING) {
                if (re & (POLLRDHUP | POLLHUP | POLLERR)) { session_end("client left before posild was reachable"); continue; }
            } else if (S.st == ST_PROXY) {
                int gone = 0;
                if (re & (POLLIN | POLLRDHUP | POLLHUP | POLLERR)) {
                    int k = can_read(1) ? pump_in(S.cfd, &S.cin, 1) : 0;   /* hang-up while blocked = gone */
                    if (k == 0) gone = 1;
                    else if (k < 0) gone = 2;
                }
                if (!gone && (re & POLLOUT) && obuf_flush(&S.to_client, S.cfd) < 0) gone = 1;
                if (gone) client_gone(gone == 1 ? "client closed" : "client protocol error");
                /* hand new requests (or our own PICCARD_CLOSE) to posild right away */
                if (S.dfd >= 0 && obuf_len(&S.to_daemon) && obuf_flush(&S.to_daemon, S.dfd) < 0) {
                    session_end("posild write error");
                    continue;
                }
            }
        }
        /* --- new connections (rejected immediately when busy) */
        if (pfd[i_l].revents & POLLIN) on_accept();

        /* --- timers */
        if (S.st == ST_CONNECTING && t >= S.next_connect) try_connect_posild();
        if (S.st == ST_PROXY && S.cfd >= 0 && obuf_len(&S.to_client)) {
            if (obuf_flush(&S.to_client, S.cfd) < 0) client_gone("client write error");
        }
        if (S.nfc_off_at && t >= S.nfc_off_at) {
            S.nfc_off_at = 0;
            if (S.close_pending && S.nfc_on && !S.picc_open) nfc_write(0, "after PICCARD_CLOSE");
            S.close_pending = 0;
        }
        if (S.st == ST_DRAIN && t >= S.deadline_drain) {
            session_end(S.drain_mask ? "client closed (reader close timed out)" : "client closed (readers closed on its behalf)");
            continue;
        }
        if (S.st == ST_PROXY && !S.got_daemon_bytes && !S.warned_silent && t >= S.t_connected + SILENT_WARN_MS) {
            S.warned_silent = 1;
            LOGW("connected to posild %d s ago but nothing received: is another client holding posild?", SILENT_WARN_MS / 1000);
        }
    }

    LOGI("stopping");
    if (S.st != ST_IDLE) session_end("posrelay stopping");
    return 0;
}
