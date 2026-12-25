package org.timeboxlab.classifier;

import ai.onnxruntime.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.text.Normalizer;
import java.util.*;
import org.json.JSONObject;

/** Local English activity classifier. The profile contains the ordered paths and all fitted weights. */
final class ActivityClassifier implements AutoCloseable {
    private static final int DIM = 768;
    private final JSONObject vocab;
    private final OrtEnvironment env = OrtEnvironment.getEnvironment();
    private final OrtSession session;
    private final float neighborWeight, minLead, minSimilarity;
    private final float[] center;
    private final float[][] weights;
    private final float[][][] examples;
    final String[] paths;

    ActivityClassifier(File folder) throws Exception {
        byte[] json = Files.readAllBytes(new File(folder, "tokenizer.json").toPath());
        vocab = new JSONObject(new String(json, StandardCharsets.UTF_8)).getJSONObject("model").getJSONObject("vocab");
        try (DataInputStream in = new DataInputStream(new BufferedInputStream(
                new FileInputStream(new File(folder, "classifier.bin"))))) {
            if (in.readInt() != 0x51544331) throw new IOException("Unknown profile");
            int n = in.readInt();
            if (n < 2 || n > 255 || in.readInt() != DIM) throw new IOException("Invalid dimensions");
            neighborWeight = in.readFloat();
            minLead = in.readFloat();
            minSimilarity = in.readFloat();
            center = vector(in);
            paths = new String[n];
            weights = new float[n][];
            examples = new float[n][][];
            for (int i = 0; i < n; i++) {
                int length = in.readInt();
                if (length < 1 || length > 8192) throw new IOException("Invalid path");
                byte[] label = new byte[length];
                in.readFully(label);
                paths[i] = new String(label, StandardCharsets.UTF_8);
                int count = in.readInt();
                if (count < 1 || count > 4096) throw new IOException("Invalid support count");
                weights[i] = vector(in);
                examples[i] = new float[count][];
                for (int j = 0; j < count; j++) examples[i][j] = vector(in);
            }
            if (!paths[n-1].equals("unspecified") || in.read() != -1) throw new IOException("Invalid profile");
        }
        try (OrtSession.SessionOptions options = new OrtSession.SessionOptions()) {
            options.setIntraOpNumThreads(4);
            options.setInterOpNumThreads(1);
            session = env.createSession(new File(folder, "model_quantized.onnx").getAbsolutePath(), options);
        }
    }

    private static float[] vector(DataInputStream in) throws IOException {
        float[] x = new float[DIM];
        for (int j = 0; j < DIM; j++) x[j] = in.readFloat();
        return x;
    }

    // WordPiece for short English entries. Reject unsupported input rather than truncating.
    long[] encode(String text) {
        String clean = Normalizer.normalize(text.toLowerCase(Locale.ROOT), Normalizer.Form.NFD)
                .replaceAll("\\p{M}", "").replace('’', '\'').trim();
        if (clean.isEmpty() || !clean.matches("[ -~]+")) throw new IllegalArgumentException();
        long[] ids = new long[256];
        ids[0] = 101;
        int n = 1;
        for (String word : clean.replaceAll("([\\p{Punct}])", " $1 ").trim().split(" +")) {
            if (word.length() > 100) throw new IllegalArgumentException();
            for (int i = 0; i < word.length();) {
                int end = word.length(), id = -1;
                while (end > i) {
                    id = vocab.optInt((i == 0 ? "" : "##") + word.substring(i, end), -1);
                    if (id >= 0) break;
                    end--;
                }
                if (id < 0 || n >= ids.length - 1) throw new IllegalArgumentException();
                ids[n++] = id;
                i = end;
            }
        }
        ids[n++] = 102;
        return Arrays.copyOf(ids, n);
    }

    private static float dot(float[] a, float[] b) {
        float s = 0;
        for (int i = 0; i < DIM; i++) s += a[i] * b[i];
        return s;
    }

    private static void normalize(float[] v) {
        float norm = (float) Math.sqrt(dot(v, v));
        if (!Float.isFinite(norm) || norm <= 0) throw new ArithmeticException();
        for (int i = 0; i < DIM; i++) v[i] /= norm;
    }

    private float[] features(long[] ids) throws OrtException {
        long[] mask = new long[ids.length];
        Arrays.fill(mask, 1);
        try (OnnxTensor tokens = OnnxTensor.createTensor(env, new long[][]{ids});
             OnnxTensor attention = OnnxTensor.createTensor(env, new long[][]{mask});
             OnnxTensor types = OnnxTensor.createTensor(env, new long[1][ids.length]);
             OrtSession.Result outputs = session.run(Map.of("input_ids", tokens,
                     "attention_mask", attention, "token_type_ids", types))) {
            float[] v = new float[DIM];
            ((OnnxTensor) outputs.get(0)).getFloatBuffer().get(v);
            normalize(v);
            for (int i = 0; i < DIM; i++) v[i] -= center[i];
            normalize(v);
            return v;
        }
    }

    static final class Prediction {
        final Integer[] order;
        final boolean strong;
        Prediction(Integer[] order, boolean strong) {
            this.order = order;
            this.strong = strong;
        }
    }

    Prediction classify(String text) throws OrtException {
        float[] q = features(encode(text));
        float[] scores = new float[paths.length], nearest = new float[paths.length];
        Integer[] order = new Integer[paths.length];
        for (int i = 0; i < paths.length; i++) {
            order[i] = i;
            nearest[i] = -1;
            for (float[] sample : examples[i]) nearest[i] = Math.max(nearest[i], dot(q, sample));
            scores[i] = dot(q, weights[i]) + neighborWeight * nearest[i];
        }
        Arrays.sort(order, (i, j) -> Float.compare(scores[j], scores[i]));
        int first = order[0];
        return new Prediction(order, first != paths.length - 1 && nearest[first] >= minSimilarity
                && scores[first] - scores[order[1]] >= minLead);
    }

    public void close() throws OrtException { session.close(); }
}
