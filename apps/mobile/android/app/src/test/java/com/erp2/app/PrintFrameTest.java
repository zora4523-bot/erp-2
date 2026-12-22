
package com.erp2.app;

import static org.junit.Assert.*;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.UUID;
import org.junit.Test;

public final class PrintFrameTest {
    @Test public void acceptsSupportedPrintersWithinBridgeLimit() {
        for (String raw : new String[] { "\033@\034&AB", "SIZE 50 mm,35 mm\r\nPRINT 1,1\r\n", "^XA^XZ" }) {
            byte[] bytes = raw.getBytes(StandardCharsets.US_ASCII);
            assertTrue(PrintFrame.valid(bytes));
            assertTrue(PrintFrame.valid(Arrays.copyOf(bytes, 192 * 1024)));
            assertFalse(PrintFrame.valid(Arrays.copyOf(bytes, 192 * 1024 + 1)));
        }
        assertFalse(PrintFrame.valid(new byte[0]));
        assertFalse(PrintFrame.valid(new byte[6]));
        assertFalse(PrintFrame.valid("plain text".getBytes(StandardCharsets.US_ASCII)));
    }

    @Test public void excludeStandardServicesFromPrinterChannels() {
        for (String prefix : new String[] { "00001800", "00001801", "00001849", "000018ff" }) {
            assertFalse(PrintFrame.customService(UUID.fromString(prefix + "-0000-1000-8000-00805f9b34fb")));
        }
        assertTrue(PrintFrame.customService(UUID.fromString("0000ff00-0000-1000-8000-00805f9b34fb")));
        assertTrue(PrintFrame.customService(UUID.fromString("00001801-1234-5678-9012-320022448877")));
    }

    @Test public void useOnlyDocumentedPrintPairInStandardServiceRange() {
        UUID service = UUID.fromString("000018f0-0000-1000-8000-00805f9b34fb");
        UUID characteristic = UUID.fromString("00002af1-0000-1000-8000-00805f9b34fb");
        assertTrue(PrintFrame.printerChannel(service, characteristic));
        assertFalse(PrintFrame.printerChannel(service, UUID.fromString("00002af2-0000-1000-8000-00805f9b34fb")));
        assertFalse(PrintFrame.printerChannel(UUID.fromString("00001849-0000-1000-8000-00805f9b34fb"), characteristic));
    }

    @Test public void bleChunksCoverTheBufferExactly() {
        for (int size : new int[] { 6, 19, 20, 21, 80, 257, 192 * 1024 }) {
            int offset = 0, chunks = 0;
            while (offset < size) {
                int end = PrintFrame.next(size, offset);
                assertTrue(end > offset && end <= size && end - offset <= 20);
                offset = end;
                chunks++;
            }
            assertEquals(size, offset);
            assertEquals((size + 19) / 20, chunks);
        }
    }
}
