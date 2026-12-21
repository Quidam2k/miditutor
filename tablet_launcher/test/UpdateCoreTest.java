package com.miditutor.launcher;

import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;

import java.io.File;
import java.io.IOException;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * Desktop test for UpdateCore (#8339): plain main, no JUnit. Serves a manifest + files from memory
 * on 127.0.0.1 and runs cases (a)-(k) of the spec against a temp root. Prints ALL PASS or exits 1.
 * Run: bash tablet_launcher/test/run_update_core_test.sh
 */
public class UpdateCoreTest {
    static final String TOKEN = "t0k";

    // what the server publishes
    static volatile String stamp = "S1";
    static final Map<String, byte[]> published = Collections.synchronizedMap(new LinkedHashMap<String, byte[]>());
    static final Map<String, byte[]> wrongBytes = Collections.synchronizedMap(new LinkedHashMap<String, byte[]>());
    static volatile String rawManifest; // non-null: served as-is
    static volatile String launcherName;
    static volatile byte[] launcherBytes;
    static volatile int launcherVersion;
    static volatile CountDownLatch entered, release; // (k): hold the manifest request
    static final AtomicInteger apkFetches = new AtomicInteger();

    static File root;
    static String base;
    static final List<String> logLines = Collections.synchronizedList(new ArrayList<String>());

    public static void main(String[] args) throws Exception {
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/tablet/", UpdateCoreTest::handle);
        server.setExecutor(Executors.newCachedThreadPool());
        server.start();
        base = "http://127.0.0.1:" + server.getAddress().getPort();
        root = Files.createTempDirectory("updatecore").toFile();
        try {
            runAll();
            for (String l : logLines) check(!l.contains(TOKEN), "token in a log line: " + l);
            System.out.println("ALL PASS");
        } catch (Throwable t) {
            t.printStackTrace();
            System.out.println("FAIL: " + t.getMessage());
            System.exit(1);
        } finally {
            server.stop(0);
        }
        System.exit(0);
    }

    static void runAll() throws Exception {
        // (a) fresh install
        stamp = "2026-12-21T07:00:00.000Z";
        put("index.html", "<html>v1</html>");
        put("stamp.js", "stamp v1");
        put("pieces.js", "pieces v1");
        put("crops/p1/a.png", "a1");
        put("crops/p1/b.png", "b1");
        put("crops/p2/c.png", "c1");
        UpdateCore.Result r = go();
        expect(r, "updated");
        eq(r.downloaded, 6, "(a) downloaded");
        check(new File(root, "installed.txt").isFile(), "(a) installed.txt written");
        List<String> order = UpdateCore.lastMoveOrder;
        eq(order.size(), 6, "(a) moves");
        eq(order.get(5), "stamp.js", "(a) stamp.js last");
        eq(order.get(4), "index.html", "(a) index.html before stamp.js");
        check(order.get(0).startsWith("crops/") && order.get(1).startsWith("crops/") && order.get(2).startsWith("crops/"),
                "(a) crops first: " + order);
        assertLocalMatches("(a)");
        check(!new File(root, ".staging").exists(), "(a) .staging cleaned");
        System.out.println("(a) fresh install ok " + order);

        // (b) second run changes nothing
        r = go();
        expect(r, "no-change");
        eq(r.downloaded, 0, "(b) downloaded");
        System.out.println("(b) no-change ok");

        // (c) one crop changes
        put("crops/p1/a.png", "a2");
        r = go();
        expect(r, "updated");
        eq(r.downloaded, 1, "(c) downloaded");
        assertLocalMatches("(c)");
        System.out.println("(c) one crop ok");

        // (d) a file served with the wrong bytes: nothing installed moves
        Map<String, String> before = snapshot();
        stamp = "2026-12-21T08:00:00.000Z";
        put("stamp.js", "stamp v2");
        put("pieces.js", "pieces v2");
        wrongBytes.put("pieces.js", bytes("pieces v2 tampered"));
        r = go();
        expect(r, "bad-hash");
        eq(r.detail, "pieces.js", "(d) detail names the file");
        eq(snapshot(), before, "(d) installed files unchanged");
        check(!new File(root, ".staging").exists(), "(d) no .staging left");
        wrongBytes.clear();
        System.out.println("(d) bad-hash ok");

        // (e) rollback: an OLDER stamp with the old content still installs
        r = go(); // install v2 first
        expect(r, "updated");
        assertLocalMatches("(e) v2");
        stamp = "2026-12-21T07:00:00.000Z";
        put("stamp.js", "stamp v1");
        put("pieces.js", "pieces v1");
        r = go();
        expect(r, "updated");
        eq(r.downloaded, 2, "(e) downloaded");
        assertLocalMatches("(e) rolled back");
        System.out.println("(e) rollback ok");

        // (f) a file dropped from the manifest is removed, and its empty crops folder too
        published.remove("crops/p2/c.png");
        stamp = "2026-12-21T09:00:00.000Z";
        put("stamp.js", "stamp v3");
        r = go();
        expect(r, "updated");
        eq(r.removed, 1, "(f) removed");
        check(!new File(root, "crops/p2/c.png").exists(), "(f) file gone");
        check(!new File(root, "crops/p2").exists(), "(f) empty folder gone");
        check(new File(root, "crops/p1/a.png").exists(), "(f) others kept");
        System.out.println("(f) prune ok");

        // (g) unsafe names are rejected before anything is touched
        before = snapshot();
        String sha = sha(bytes("x"));
        for (String bad : Arrays.asList("../x", "/etc/x", "a\\b", "./x", "crops/../../x", "crops/.hidden",
                ".staging/x", "installed.txt", "a/b/c/d/e")) {
            rawManifest = "stamp\tS9\nfile\t" + sha + "\t1\t" + bad + "\n";
            r = go();
            expect(r, "bad-manifest");
        }
        rawManifest = "stamp\tS9\nstamp\tS10\n";
        expect(go(), "bad-manifest");
        rawManifest = "stamp\tS9\nfile\tnothex\t1\tx\n";
        expect(go(), "bad-manifest");
        rawManifest = "stamp\tS9\nfile\t" + sha + "\t1\tx\nfile\t" + sha + "\t1\tx\n";
        expect(go(), "bad-manifest");
        rawManifest = null;
        eq(snapshot(), before, "(g) nothing touched");
        System.out.println("(g) bad-manifest ok");

        // (h) wrong token
        r = UpdateCore.run(Collections.singletonList(base), "nope", root, 9, UpdateCoreTest::log);
        expect(r, "denied");
        System.out.println("(h) denied ok");

        // (i) first base unreachable, second answers
        r = UpdateCore.run(Arrays.asList("http://127.0.0.1:1", base + "/"), TOKEN, root, 9, UpdateCoreTest::log);
        check(r.kind.equals("no-change") || r.kind.equals("updated"), "(i) got " + r);
        r = UpdateCore.run(Collections.singletonList("http://127.0.0.1:1"), TOKEN, root, 9, UpdateCoreTest::log);
        expect(r, "offline");
        System.out.println("(i) fallback base ok");

        // (j) newer launcher: downloaded once, verified, reused; not offered when we are current
        launcherName = "piano-tutor.apk";
        launcherBytes = bytes("fake apk bytes 1.8");
        launcherVersion = 10;
        r = go();
        expect(r, "no-change");
        check(r.launcherApk != null && r.launcherApk.isFile(), "(j) apk present");
        eq(sha(Files.readAllBytes(r.launcherApk.toPath())), sha(launcherBytes), "(j) apk sha");
        eq(r.launcherVersion, 10, "(j) version");
        r = go();
        check(r.launcherApk != null, "(j) still offered");
        eq(apkFetches.get(), 1, "(j) reused, not fetched again");
        r = UpdateCore.run(Collections.singletonList(base), TOKEN, root, 10, UpdateCoreTest::log);
        check(r.launcherApk == null, "(j) not offered to version 10");
        check(!new File(root, ".apk").exists(), "(j) installed apk cleaned up");
        launcherName = null;
        System.out.println("(j) launcher ok");

        // (k) a second run while the first waits on the server is "busy"
        entered = new CountDownLatch(1);
        release = new CountDownLatch(1);
        final UpdateCore.Result[] first = new UpdateCore.Result[1];
        Thread t = new Thread(() -> first[0] = go());
        t.start();
        check(entered.await(10, TimeUnit.SECONDS), "(k) first run reached the server");
        r = go();
        expect(r, "busy");
        release.countDown();
        t.join(10000);
        entered = null;
        check(first[0] != null && first[0].kind.equals("no-change"), "(k) first run finished: " + first[0]);
        expect(go(), "no-change"); // the flag was released
        System.out.println("(k) busy ok");
    }

    // ------------------------------------------------------------ server

    static void handle(HttpExchange ex) throws IOException {
        try {
            if (!("Bearer " + TOKEN).equals(ex.getRequestHeaders().getFirst("Authorization"))) {
                reply(ex, 401, new byte[0]);
                return;
            }
            String path = ex.getRequestURI().getPath();
            if (path.equals("/tablet/manifest")) {
                CountDownLatch e = entered, rel = release;
                if (e != null) {
                    e.countDown();
                    try {
                        rel.await(10, TimeUnit.SECONDS);
                    } catch (InterruptedException ignored) {
                        // test ends
                    }
                }
                reply(ex, 200, bytes(rawManifest != null ? rawManifest : manifest()));
                return;
            }
            String name = path.substring("/tablet/file/".length());
            byte[] body = wrongBytes.get(name);
            if (body == null) body = published.get(name);
            if (body == null && name.equals(launcherName)) {
                apkFetches.incrementAndGet();
                body = launcherBytes;
            }
            reply(ex, body == null ? 404 : 200, body == null ? new byte[0] : body);
        } finally {
            ex.close();
        }
    }

    static String manifest() {
        StringBuilder sb = new StringBuilder("stamp\t" + stamp + "\r\n\n");
        sb.append("future\tignored record\n");
        synchronized (published) {
            for (Map.Entry<String, byte[]> e : published.entrySet()) {
                sb.append("file\t").append(sha(e.getValue())).append('\t').append(e.getValue().length)
                        .append('\t').append(e.getKey()).append('\n');
            }
        }
        if (launcherName != null) {
            sb.append("launcher\t").append(launcherVersion).append('\t').append(sha(launcherBytes)).append('\t')
                    .append(launcherBytes.length).append('\t').append(launcherName).append('\n');
        }
        return sb.toString();
    }

    static void reply(HttpExchange ex, int code, byte[] body) throws IOException {
        ex.sendResponseHeaders(code, body.length == 0 ? -1 : body.length);
        if (body.length > 0) {
            OutputStream os = ex.getResponseBody();
            os.write(body);
            os.close();
        }
    }

    // ------------------------------------------------------------ helpers

    static UpdateCore.Result go() {
        UpdateCore.Result r = UpdateCore.run(Collections.singletonList(base), TOKEN, root, 9, UpdateCoreTest::log);
        check(!r.detail.contains(TOKEN), "token in detail");
        return r;
    }

    static void log(String s) {
        logLines.add(s);
    }

    static void put(String name, String content) {
        published.put(name, bytes(content));
    }

    static byte[] bytes(String s) {
        return s.getBytes(StandardCharsets.UTF_8);
    }

    static void assertLocalMatches(String tag) throws IOException {
        synchronized (published) {
            for (Map.Entry<String, byte[]> e : published.entrySet()) {
                File f = new File(root, e.getKey());
                check(f.isFile() && Arrays.equals(Files.readAllBytes(f.toPath()), e.getValue()), tag + " content of " + e.getKey());
            }
        }
    }

    /** Every file under root (relative name -> sha), installed.txt included. */
    static Map<String, String> snapshot() throws IOException {
        Map<String, String> out = new TreeMap<String, String>();
        walk(root, "", out);
        return out;
    }

    static void walk(File dir, String prefix, Map<String, String> out) throws IOException {
        File[] kids = dir.listFiles();
        if (kids == null) return;
        for (File k : kids) {
            if (k.isDirectory()) walk(k, prefix + k.getName() + "/", out);
            else out.put(prefix + k.getName(), sha(Files.readAllBytes(k.toPath())));
        }
    }

    static String sha(byte[] b) {
        try {
            StringBuilder sb = new StringBuilder();
            for (byte x : MessageDigest.getInstance("SHA-256").digest(b)) sb.append(String.format("%02x", x));
            return sb.toString();
        } catch (Exception e) {
            throw new RuntimeException(e);
        }
    }

    static void expect(UpdateCore.Result r, String kind) {
        check(r.kind.equals(kind), "expected " + kind + ", got " + r);
    }

    static void eq(Object got, Object want, String what) {
        check(got.equals(want), what + ": got " + got + ", want " + want);
    }

    static void check(boolean ok, String msg) {
        if (!ok) throw new AssertionError(msg);
    }
}
