package org.timeboxlab.classifier;

import java.io.File;
import java.nio.file.*;
import org.json.JSONArray;

public class Verify {
    public static void main(String[] args) throws Exception {
        JSONArray rows = new JSONArray(new String(Files.readAllBytes(Paths.get("queries.json")), "UTF-8"));
        long start = System.nanoTime();
        try (ActivityClassifier model = new ActivityClassifier(new File("."))) {
            model.classify("Warm up");
            System.out.println("cold " + (System.nanoTime() - start)/1e6);
            for (int i = 0; i < rows.length(); i++) {
                JSONArray row = rows.getJSONArray(i);
                String phrase = row.getString(0);
                start = System.nanoTime();
                ActivityClassifier.Prediction result = model.classify(phrase);
                double ms = (System.nanoTime() - start)/1e6;
                long[] ids = model.encode(phrase);
                JSONArray tokens = row.getJSONArray(1);
                if (tokens.length() != ids.length) throw new AssertionError("length " + i);
                for (int j = 0; j < ids.length; j++)
                    if (ids[j] != tokens.getLong(j)) throw new AssertionError("token " + i);
                for (int j = 0; j < 3; j++)
                    if (result.order[j] != row.getJSONArray(2).getInt(j)) throw new AssertionError("rank " + i);
                if (row.getBoolean(3) != result.strong) throw new AssertionError("decision " + i);
                System.out.println(i + " " + ms + " " + result.order[0] + " " + result.strong);
            }
        }
    }
}
