package com.latser.analysis;

import java.math.BigInteger;
import java.util.Comparator;
import java.util.regex.Pattern;

/** 글자 속 숫자를 숫자로 비교한다. seg-2가 seg-10보다 앞이다 */
public enum NaturalOrder implements Comparator<String> {
    INSTANCE;

    private static final Pattern BETWEEN = Pattern.compile("(?<=[0-9])(?=[^0-9])|(?<=[^0-9])(?=[0-9])");
    private static final Pattern DIGITS = Pattern.compile("[0-9]+");

    @Override
    public int compare(String a, String b) {
        String[] x = BETWEEN.split(a);
        String[] y = BETWEEN.split(b);
        for (int i = 0; i < Math.min(x.length, y.length); i++) {
            boolean numbers = DIGITS.matcher(x[i]).matches() && DIGITS.matcher(y[i]).matches();
            int c = numbers ? new BigInteger(x[i]).compareTo(new BigInteger(y[i])) : x[i].compareTo(y[i]);
            if (c != 0) {
                return c;
            }
        }
        return x.length != y.length ? Integer.compare(x.length, y.length) : a.compareTo(b);
    }
}
