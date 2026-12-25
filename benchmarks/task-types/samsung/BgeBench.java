import ai.onnxruntime.*;
import java.io.*;
import java.nio.file.*;
import java.util.*;
import org.json.*;

// Standalone Android benchmark. ASCII WordPiece is checked against every host token ID.
public class BgeBench {
    static JSONObject vocab;
    static OrtEnvironment env;
    static OrtSession session;

    static String read(String file) throws Exception {
        return new String(Files.readAllBytes(Paths.get(file)), "UTF-8");
    }

    static long[] encode(String text) throws Exception {
        ArrayList<Long> ids = new ArrayList<>();
        ids.add(101L);
        for (String word : text.toLowerCase(Locale.ROOT).replaceAll("([\\p{Punct}])", " $1 ").trim().split("\\s+")) {
            int i = 0;
            while (i < word.length()) {
                int end = word.length();
                while (end > i && !vocab.has((i == 0 ? "" : "##") + word.substring(i, end))) end--;
                if (end == i) throw new IllegalArgumentException("Unsupported benchmark token");
                ids.add(vocab.getLong((i == 0 ? "" : "##") + word.substring(i, end)));
                i = end;
            }
        }
        ids.add(102L);
        long[] result = new long[ids.size()];
        for (int i = 0; i < ids.size(); i++) result[i] = ids.get(i);
        return result;
    }

    static float[] embed(String text) throws Exception {
        long[] ids = encode(text), mask = new long[ids.length];
        Arrays.fill(mask, 1);
        try (OnnxTensor tokens = OnnxTensor.createTensor(env, new long[][]{ids});
             OnnxTensor attention = OnnxTensor.createTensor(env, new long[][]{mask});
             OnnxTensor types = OnnxTensor.createTensor(env, new long[1][ids.length]);
             OrtSession.Result outputs = session.run(Map.of("input_ids", tokens,
                     "attention_mask", attention, "token_type_ids", types))) {
            float[] v = new float[768];
            ((OnnxTensor) outputs.get(0)).getFloatBuffer().get(v);
            double norm = 0;
            for (float x : v) norm += x * x;
            norm = Math.sqrt(norm);
            for (int j = 0; j < v.length; j++) v[j] /= norm;
            return v;
        }
    }

    static int rss() throws Exception {
        for (String line : Files.readAllLines(Paths.get("/proc/self/status")))
            if (line.startsWith("VmRSS:")) return Integer.parseInt(line.split("\\s+")[1]);
        return -1;
    }

    static double elapsed(long start) { return (System.nanoTime() - start) / 1e6; }

    public static void main(String[] args) throws Exception {
        JSONArray inputs = new JSONArray(read("inputs.json"));
        int n = Integer.parseInt(args[0]);
        int before = rss();
        long start = System.nanoTime();
        vocab = new JSONObject(read("tokenizer.json")).getJSONObject("model").getJSONObject("vocab");
        env = OrtEnvironment.getEnvironment();
        try (OrtSession.SessionOptions opts = new OrtSession.SessionOptions()) {
            opts.setIntraOpNumThreads(4);
            opts.setInterOpNumThreads(1);
            session = env.createSession(new File("model_quantized.onnx").getAbsolutePath(), opts);
        }
        embed(inputs.getJSONArray(0).getString(0));
        System.out.println("cold " + elapsed(start));
        for (int i = 0; i < inputs.length(); i++) {
            JSONArray pair = inputs.getJSONArray(i), expected = pair.getJSONArray(1);
            long[] ids = encode(pair.getString(0));
            if (ids.length != expected.length()) throw new AssertionError(i);
            for (int j = 0; j < ids.length; j++) if (ids[j] != expected.getLong(j)) throw new AssertionError(i);
        }
        start = System.nanoTime();
        float[][] catalog = new float[n][];
        for (int i = 0; i < n; i++) catalog[i] = embed(inputs.getJSONArray(i).getString(0));
        System.out.println("catalog " + elapsed(start));
        for (int i = n; i < inputs.length(); i++) {
            String text = inputs.getJSONArray(i).getString(0);
            start = System.nanoTime();
            float[] v = embed(text);
            float[] scores = new float[n];
            int best = 0;
            for (int k = 0; k < n; k++) {
                for (int j = 0; j < v.length; j++) scores[k] += v[j] * catalog[k][j];
                if (scores[k] > scores[best]) best = k;
            }
            System.out.println("row " + elapsed(start) + " " + best + " " + Arrays.toString(scores));
        }
        System.out.println("rss_delta_kib " + (rss() - before));
        session.close();
    }
}
