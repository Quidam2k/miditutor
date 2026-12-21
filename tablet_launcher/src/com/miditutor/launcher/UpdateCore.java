package com.miditutor.launcher;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.Charset;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.regex.Pattern;

/**
 * Launcher 1.8 (#8339): brings the tablet's offline web copy (/sdcard/MidiTutor) up to date from
 * Solace's /tablet/manifest. Pure Java (no android.*), so tablet_launcher/test/UpdateCoreTest.java
 * runs it on a desktop JDK. Everything is downloaded into .staging and sha256-checked before a single
 * installed file moves; stamp.js lands last, because an open tutor tab reloads when it changes.
 * Stamps are compared by equality: an older stamp is a rollback and installs like any update.
 * The token goes only into the Authorization header, never into a log line or Result.detail.
 */
public final class UpdateCore {

    public interface Log { void line(String msg); }

    public static final class Result {
        /** updated | no-change | offline | denied | bad-hash | bad-manifest | busy | error */
        public final String kind;
        public final String stamp;
        public final int downloaded;
        public final int removed;
        public final String detail;
        public final int launcherVersion;
        /** Non-null: a verified newer launcher APK is waiting here, offer the install. */
        public final File launcherApk;

        Result(String kind, String stamp, int downloaded, int removed, String detail,
               int launcherVersion, File launcherApk) {
            this.kind = kind;
            this.stamp = stamp;
            this.downloaded = downloaded;
            this.removed = removed;
            this.detail = detail == null ? "" : detail;
            this.launcherVersion = launcherVersion;
            this.launcherApk = launcherApk;
        }

        static Result of(String kind, String stamp, int downloaded, String detail) {
            return new Result(kind, stamp, downloaded, 0, detail, 0, null);
        }

        @Override
        public String toString() {
            return kind + " stamp=" + stamp + " downloaded=" + downloaded + " removed=" + removed
                    + (detail.isEmpty() ? "" : " detail=" + detail)
                    + (launcherApk == null ? "" : " launcher=" + launcherVersion);
        }
    }

    /** Names moved into place by the most recent run, in order (read by the test). */
    static volatile List<String> lastMoveOrder = new ArrayList<String>();

    private static final AtomicBoolean RUNNING = new AtomicBoolean(false);
    private static final Charset UTF8 = Charset.forName("UTF-8");
    private static final Pattern NAME_RE = Pattern.compile("^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+){0,3}$");
    private static final Pattern SHA_RE = Pattern.compile("^[0-9a-fA-F]{64}$");
    private static final int CONNECT_TIMEOUT = 5000;
    private static final int READ_TIMEOUT = 20000;
    private static final int MAX_MANIFEST = 8 * 1024 * 1024;

    private UpdateCore() { }

    private static final class Entry {
        final String sha;
        final long size;
        final String name;
        Entry(String sha, long size, String name) {
            this.sha = sha;
            this.size = size;
            this.name = name;
        }
    }

    private static final class Manifest {
        String stamp;
        final Map<String, Entry> files = new LinkedHashMap<String, Entry>();
        Entry launcher;
        int launcherVersion;
    }

    /** A failure that maps straight to a Result kind; the message is a file name or reason, never the token. */
    private static final class Fail extends Exception {
        private static final long serialVersionUID = 1L;
        final String kind;
        Fail(String kind, String detail) {
            super(detail);
            this.kind = kind;
        }
    }

    public static Result run(List<String> bases, String token, File root, int ownVersionCode, Log log) {
        if (!RUNNING.compareAndSet(false, true)) return Result.of("busy", null, 0, "update already running");
        String tok = token == null ? "" : token;
        try {
            return doRun(bases, tok, root, ownVersionCode, log);
        } catch (Throwable t) {
            String msg = t.getClass().getSimpleName() + (t.getMessage() == null ? "" : ": " + t.getMessage());
            if (!tok.isEmpty()) msg = msg.replace(tok, "***");
            return Result.of("error", null, 0, msg);
        } finally {
            RUNNING.set(false);
        }
    }

    private static void say(Log log, String msg) {
        if (log == null) return;
        try {
            log.line(msg);
        } catch (RuntimeException ignored) {
            // logging must never break an update
        }
    }

    private static Result doRun(List<String> bases, String token, File root, int ownVersion, Log log)
            throws Exception {
        lastMoveOrder = new ArrayList<String>();

        // 1. the first base that serves the manifest wins, and serves every download too
        String winner = null;
        String manifestText = null;
        boolean denied = false;
        for (String b : bases == null ? new ArrayList<String>() : bases) {
            String base = b == null ? "" : b.trim();
            while (base.endsWith("/")) base = base.substring(0, base.length() - 1);
            if (base.isEmpty()) continue;
            HttpURLConnection c = null;
            try {
                c = open(base + "/tablet/manifest", token);
                int code = c.getResponseCode();
                if (code == 200) {
                    InputStream in = c.getInputStream();
                    try {
                        manifestText = new String(readAll(in, MAX_MANIFEST), UTF8);
                    } finally {
                        in.close();
                    }
                    winner = base;
                    break;
                }
                if (code == 401 || code == 403) denied = true;
                say(log, hostOf(base) + " answered HTTP " + code);
            } catch (IOException e) {
                say(log, hostOf(base) + " unreachable");
            } finally {
                if (c != null) c.disconnect();
            }
        }
        if (winner == null) {
            return Result.of(denied ? "denied" : "offline", null, 0, denied ? "access denied" : "no server reachable");
        }
        say(log, "Manifest from " + hostOf(winner));

        // 2. validate everything before touching anything
        Manifest mf;
        try {
            mf = parse(manifestText, true);
        } catch (Fail f) {
            say(log, "Bad manifest: " + f.getMessage());
            return Result.of("bad-manifest", null, 0, f.getMessage());
        }
        Manifest old = new Manifest();
        File installedFile = new File(root, "installed.txt");
        if (installedFile.isFile()) {
            try {
                old = parse(new String(readAll(new FileInputStream(installedFile), Integer.MAX_VALUE), UTF8), false);
            } catch (Exception e) {
                old = new Manifest(); // unreadable state = treat as nothing installed
            }
        }
        say(log, "Stamp " + (old.stamp == null ? "(none)" : old.stamp) + " -> " + mf.stamp);

        // 3. a file is current when installed.txt names the same sha and the local copy has the size
        List<Entry> need = new ArrayList<Entry>();
        for (Entry e : mf.files.values()) {
            Entry inst = old.files.get(e.name);
            File local = new File(root, e.name);
            if (inst == null || !inst.sha.equals(e.sha) || !local.isFile() || local.length() != e.size) need.add(e);
        }

        int downloaded = 0;
        int removed = 0;
        String kind;
        if (mf.stamp.equals(old.stamp) && need.isEmpty()) {
            kind = "no-change";
            say(log, "Files are current");
        } else {
            File staging = new File(root, ".staging");
            deleteRecursive(staging);
            try {
                // 4. download + verify all, or nothing moves
                try {
                    for (Entry e : need) {
                        download(winner, token, e, new File(staging, e.name));
                        downloaded++;
                    }
                } catch (Fail f) {
                    say(log, "Download failed: " + f.kind + " " + f.getMessage());
                    return Result.of(f.kind, mf.stamp, downloaded, f.getMessage());
                } catch (IOException ioe) {
                    say(log, "Network error during download");
                    return Result.of("offline", mf.stamp, downloaded, "network error");
                }

                // 5. swap: crops/ first, then the rest, then index.html, stamp.js last
                List<String> order = new ArrayList<String>();
                for (Entry e : need) if (e.name.startsWith("crops/")) order.add(e.name);
                for (Entry e : need) {
                    if (!e.name.startsWith("crops/") && !e.name.equals("index.html") && !e.name.equals("stamp.js")) {
                        order.add(e.name);
                    }
                }
                for (Entry e : need) if (e.name.equals("index.html")) order.add(e.name);
                for (Entry e : need) if (e.name.equals("stamp.js")) order.add(e.name);
                List<String> moved = new ArrayList<String>();
                lastMoveOrder = moved;
                for (String name : order) {
                    moveInto(new File(staging, name), new File(root, name));
                    moved.add(name);
                }

                // 6. prune what the new build no longer lists (old names were validated by parse)
                for (String name : old.files.keySet()) {
                    if (mf.files.containsKey(name)) continue;
                    File f = new File(root, name);
                    if (f.isFile() && f.delete()) removed++;
                }
                deleteEmptyDirs(new File(root, "crops"));

                // 7. installed.txt: written to .tmp, then renamed over
                StringBuilder sb = new StringBuilder();
                sb.append("stamp\t").append(mf.stamp).append('\n');
                for (Entry e : mf.files.values()) {
                    sb.append("file\t").append(e.sha).append('\t').append(e.size).append('\t').append(e.name).append('\n');
                }
                File tmp = new File(root, "installed.txt.tmp");
                OutputStream os = new FileOutputStream(tmp);
                try {
                    os.write(sb.toString().getBytes(UTF8));
                } finally {
                    os.close();
                }
                // POSIX rename replaces atomically; the delete is only for a desktop (Windows) test run.
                if (!tmp.renameTo(installedFile) && !(installedFile.delete() && tmp.renameTo(installedFile))) {
                    throw new IOException("cannot write installed.txt");
                }
            } finally {
                deleteRecursive(staging);
            }
            kind = "updated";
            say(log, "Downloaded " + downloaded + ", removed " + removed);
        }

        // 8. launcher: kind still reflects the files; launcherApk non-null means offer the install
        File apkDir = new File(root, ".apk");
        if (mf.launcher == null || mf.launcherVersion <= ownVersion) {
            deleteRecursive(apkDir); // nothing newer to offer: drop any APK already installed
            return new Result(kind, mf.stamp, downloaded, removed, "", 0, null);
        }
        Entry le = mf.launcher;
        File apk = new File(apkDir, le.name);
        String detail = "";
        try {
            if (apk.isFile() && apk.length() == le.size && sha256File(apk).equals(le.sha)) {
                say(log, "Launcher " + mf.launcherVersion + " already downloaded");
            } else {
                deleteRecursive(apkDir);
                File part = new File(apkDir, le.name + ".part");
                try {
                    download(winner, token, le, part);
                    moveInto(part, apk);
                } finally {
                    part.delete();
                }
                say(log, "Launcher " + mf.launcherVersion + " downloaded");
            }
            return new Result(kind, mf.stamp, downloaded, removed, "", mf.launcherVersion, apk);
        } catch (Fail f) {
            detail = "launcher " + f.kind;
        } catch (IOException ioe) {
            detail = "launcher offline";
        }
        say(log, "Launcher download failed: " + detail);
        return new Result(kind, mf.stamp, downloaded, removed, detail, 0, null);
    }

    /** Client-side guard on every name: no "..", no leading "/", no "\", no dot segments, at most 4 deep. */
    static boolean validName(String name) {
        if (name == null || !NAME_RE.matcher(name).matches() || name.contains("..")) return false;
        if (name.equals("installed.txt") || name.equals("installed.txt.tmp")) return false;
        for (String seg : name.split("/")) {
            if (seg.startsWith(".")) return false; // also covers .staging, .apk, "." and ".."
        }
        return true;
    }

    /** strict = the server's manifest (any fault rejects it); lenient = our own installed.txt (skip bad lines). */
    private static Manifest parse(String text, boolean strict) throws Fail {
        Manifest m = new Manifest();
        int stamps = 0;
        for (String raw : text.split("\n")) {
            String line = raw.endsWith("\r") ? raw.substring(0, raw.length() - 1) : raw;
            if (line.trim().isEmpty()) continue;
            String[] p = line.split("\t", -1);
            if (p[0].equals("stamp")) {
                if (p.length != 2 || p[1].isEmpty()) {
                    if (strict) throw new Fail("bad-manifest", "malformed stamp record");
                    continue;
                }
                if (++stamps > 1 && strict) throw new Fail("bad-manifest", "more than one stamp");
                m.stamp = p[1];
            } else if (p[0].equals("file")) {
                Entry e = parseEntry(p, 1, strict);
                if (e == null) continue;
                if (m.files.containsKey(e.name)) {
                    if (strict) throw new Fail("bad-manifest", "duplicate name: " + e.name);
                    continue;
                }
                m.files.put(e.name, e);
            } else if (p[0].equals("launcher")) {
                int ver;
                try {
                    ver = Integer.parseInt(p.length > 1 ? p[1].trim() : "");
                } catch (NumberFormatException nfe) {
                    if (strict) throw new Fail("bad-manifest", "bad launcher version");
                    continue;
                }
                Entry e = parseEntry(p, 2, strict);
                if (e == null) continue;
                if (m.launcher != null && strict) throw new Fail("bad-manifest", "more than one launcher");
                m.launcher = e;
                m.launcherVersion = ver;
            }
            // unknown kinds are ignored
        }
        if (strict) {
            if (stamps != 1) throw new Fail("bad-manifest", "expected exactly one stamp");
            // "a" and "a/b" can't both be files: the swap would fail halfway through
            Set<String> names = m.files.keySet();
            for (String n : names) {
                for (int i = n.indexOf('/'); i > 0; i = n.indexOf('/', i + 1)) {
                    if (names.contains(n.substring(0, i))) throw new Fail("bad-manifest", "file and folder: " + n);
                }
            }
        }
        return m;
    }

    /** p[off]=sha, p[off+1]=size, p[off+2]=name, and nothing after. */
    private static Entry parseEntry(String[] p, int off, boolean strict) throws Fail {
        String why = null;
        long size = -1;
        if (p.length != off + 3) {
            why = "malformed record";
        } else if (!SHA_RE.matcher(p[off]).matches()) {
            why = "bad sha";
        } else if (!validName(p[off + 2])) {
            why = "bad name";
        } else {
            try {
                size = Long.parseLong(p[off + 1].trim());
            } catch (NumberFormatException nfe) {
                size = -1;
            }
            if (size < 0) why = "bad size";
        }
        if (why != null) {
            String name = p.length > off + 2 ? p[off + 2] : "";
            if (strict) throw new Fail("bad-manifest", why + ": " + (name.length() > 80 ? name.substring(0, 80) : name));
            return null;
        }
        return new Entry(p[off].toLowerCase(), size, p[off + 2]);
    }

    private static HttpURLConnection open(String url, String token) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setConnectTimeout(CONNECT_TIMEOUT);
        c.setReadTimeout(READ_TIMEOUT);
        c.setInstanceFollowRedirects(false);
        c.setRequestProperty("Authorization", "Bearer " + token);
        return c;
    }

    private static String hostOf(String base) {
        try {
            return new URL(base).getHost();
        } catch (Exception e) {
            return "?";
        }
    }

    private static byte[] readAll(InputStream in, int max) throws IOException {
        try {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[16384];
            int n;
            while ((n = in.read(buf)) > 0) {
                out.write(buf, 0, n);
                if (out.size() > max) throw new IOException("response too large");
            }
            return out.toByteArray();
        } finally {
            in.close();
        }
    }

    /** Streams one file to dest, hashing as it writes. Bad size or sha: dest deleted, Fail("bad-hash"). */
    private static void download(String base, String token, Entry e, File dest) throws IOException, Fail {
        File parent = dest.getParentFile();
        if (parent != null) parent.mkdirs();
        StringBuilder path = new StringBuilder();
        for (String seg : e.name.split("/")) path.append('/').append(URLEncoder.encode(seg, "UTF-8").replace("+", "%20"));
        HttpURLConnection c = open(base + "/tablet/file" + path, token);
        boolean ok = false;
        try {
            int code = c.getResponseCode();
            if (code == 401 || code == 403) throw new Fail("denied", e.name);
            if (code != 200) throw new Fail("error", "HTTP " + code + " for " + e.name);
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            long count = 0;
            InputStream in = c.getInputStream();
            OutputStream out = new FileOutputStream(dest);
            try {
                byte[] buf = new byte[16384];
                int n;
                while ((n = in.read(buf)) > 0 && count <= e.size) {
                    count += n;
                    md.update(buf, 0, n);
                    out.write(buf, 0, n);
                }
            } finally {
                out.close();
                in.close();
            }
            if (count != e.size || !hex(md.digest()).equals(e.sha)) throw new Fail("bad-hash", e.name);
            ok = true;
        } catch (java.security.NoSuchAlgorithmException nsa) {
            throw new IOException("SHA-256 unavailable");
        } finally {
            c.disconnect();
            if (!ok) dest.delete();
        }
    }

    private static String hex(byte[] b) {
        char[] d = "0123456789abcdef".toCharArray();
        char[] o = new char[b.length * 2];
        for (int i = 0; i < b.length; i++) {
            o[i * 2] = d[(b[i] >> 4) & 15];
            o[i * 2 + 1] = d[b[i] & 15];
        }
        return new String(o);
    }

    private static String sha256File(File f) throws IOException {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            InputStream in = new FileInputStream(f);
            try {
                byte[] buf = new byte[16384];
                int n;
                while ((n = in.read(buf)) > 0) md.update(buf, 0, n);
            } finally {
                in.close();
            }
            return hex(md.digest());
        } catch (java.security.NoSuchAlgorithmException nsa) {
            throw new IOException("SHA-256 unavailable");
        }
    }

    /** renameTo, falling back to copy + delete (staging and target on different mounts). */
    private static void moveInto(File from, File to) throws IOException {
        File parent = to.getParentFile();
        if (parent != null) parent.mkdirs();
        if (to.exists() && !to.delete()) throw new IOException("cannot replace " + to.getName());
        if (from.renameTo(to)) return;
        InputStream in = new FileInputStream(from);
        try {
            OutputStream out = new FileOutputStream(to);
            try {
                byte[] buf = new byte[16384];
                int n;
                while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
            } finally {
                out.close();
            }
        } finally {
            in.close();
        }
        from.delete();
    }

    private static void deleteRecursive(File f) {
        File[] kids = f.listFiles();
        if (kids != null) for (File k : kids) deleteRecursive(k);
        f.delete();
    }

    /** Removes empty folders below dir (dir itself stays). */
    private static void deleteEmptyDirs(File dir) {
        File[] kids = dir.listFiles();
        if (kids == null) return;
        for (File k : kids) {
            if (!k.isDirectory()) continue;
            deleteEmptyDirs(k);
            String[] left = k.list();
            if (left != null && left.length == 0) k.delete();
        }
    }
}
