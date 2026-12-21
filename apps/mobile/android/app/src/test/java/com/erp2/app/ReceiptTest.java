package com.erp2.app;

import static org.junit.Assert.*;
import java.nio.charset.Charset;
import java.util.List;
import org.junit.Test;

public final class ReceiptTest {
    private static String body(String text, int width) {
        byte[] data = Receipt.encode(List.of(text), width);
        assertEquals(27, data[0]);
        assertEquals(28, data[2]);
        assertArrayEquals(new byte[] {29, 'r', 1}, java.util.Arrays.copyOfRange(data, data.length - 3, data.length));
        return new String(data, 4, data.length - 11, Charset.forName("GBK"));
    }

    @Test public void doesNotSplitChineseAtPaperEdge() {
        for (int width : new int[] {32, 48}) {
            String line = "9".repeat(width - 1);
            assertEquals(line + "\n箱", body(line + "箱", width));
            assertEquals("牛奶 2 箱", body("牛奶 2 箱", width));
        }
    }

    @Test public void customerTextCannotControlThePrinter() {
        assertEquals("商店 @  V  ", body("商店\033@\r\035V\n\0", 32));
        assertThrows(IllegalArgumentException.class, () -> Receipt.encode(List.of("商品"), 0));
    }

    @Test public void missingOrUnknownStatusRequiresConfirmation() {
        assertTrue(Receipt.paperPresent(0));
        assertTrue(Receipt.paperPresent(3));
        for (int status : new int[] {12, 15, -1, 0xFF, 8, 1}) assertFalse(Receipt.paperPresent(status));
    }

    @Test public void serverAddressIsBoundToAnOrigin() {
        assertTrue(SessionStore.allowed("https://erp.example.com:8443", false));
        assertTrue(SessionStore.allowed("http://127.0.0.1:8000", true));
        assertFalse(SessionStore.allowed("http://127.0.0.1:8000", false));
        for (String invalid : List.of("http://example.com", "http://localhost.example.com",
                "https://example.com/path", "https://user@example.com", "https://example.com?x",
                "https://example.com#x", "file:///data", "", "https://")) {
            assertFalse(invalid, SessionStore.allowed(invalid, true));
        }
    }
}
