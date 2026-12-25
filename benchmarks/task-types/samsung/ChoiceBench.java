import ai.onnxruntime.*;
import java.io.File;
import java.nio.file.*;
import java.util.*;
import org.json.JSONArray;

// Run pre-encoded TypeStrict choice questions without installing an APK.
public class ChoiceBench {
    static long[] longs(JSONArray a) throws Exception {
        long[] values = new long[a.length()];
        for (int i = 0; i < values.length; i++) values[i] = a.getLong(i);
        return values;
    }

    public static void main(String[] args) throws Exception {
        JSONArray rows = new JSONArray(new String(Files.readAllBytes(Paths.get("questions.json")), "UTF-8"));
        OrtEnvironment env = OrtEnvironment.getEnvironment();
        try (OrtSession.SessionOptions options = new OrtSession.SessionOptions()) {
            options.setIntraOpNumThreads(4);
            options.setInterOpNumThreads(1);
            try (OrtSession session = env.createSession(new File("model_int8.onnx").getAbsolutePath(), options)) {
                for (int i = -1; i < rows.length(); i++) {
                    JSONArray row = rows.getJSONArray(Math.max(i, 0));
                    long[] ids = longs(row.getJSONArray(0)), positions = longs(row.getJSONArray(1));
                    boolean[] mask = new boolean[ids.length], valid = new boolean[positions.length];
                    for (int k = 0; k < ids.length; k++) mask[k] = ids[k] != 50283;
                    Arrays.fill(valid, true);
                    long start = System.nanoTime();
                    try (OnnxTensor tokens = OnnxTensor.createTensor(env, new long[][]{ids});
                         OnnxTensor padding = OnnxTensor.createTensor(env, new boolean[][]{mask});
                         OnnxTensor opts = OnnxTensor.createTensor(env, new long[][]{positions});
                         OnnxTensor active = OnnxTensor.createTensor(env, new boolean[][]{valid});
                         OnnxTensor type = OnnxTensor.createTensor(env, new long[]{1});
                         OrtSession.Result result = session.run(Map.of("ids", tokens, "pad_mask", padding,
                                  "opt_positions", opts, "opt_mask", active, "qtype", type))) {
                        float[] scores = new float[positions.length];
                        ((OnnxTensor) result.get("logits").get()).getFloatBuffer().get(scores);
                        int best = 0;
                        for (int j = 0; j < scores.length; j++) {
                            if (!Float.isFinite(scores[j])) throw new AssertionError(i);
                            if (scores[j] > scores[best]) best = j;
                        }
                        double ms = (System.nanoTime() - start) / 1e6;
                        if (i >= 0) System.out.println(i + " " + ms + " " + best);
                    }
                }
            }
        }
    }
}
