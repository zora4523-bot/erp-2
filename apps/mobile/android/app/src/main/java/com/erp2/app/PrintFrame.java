package com.erp2.app;

import java.nio.charset.StandardCharsets;
import java.util.UUID;

/** 限制单个桥调用的大小，拒绝非打印类型的消息。 */
final class PrintFrame {
    static boolean valid(byte[] data) {
        if (data.length < 6 || data.length > 192 * 1024) return false;
        String start = new String(data, 0, 6, StandardCharsets.US_ASCII);
        return start.startsWith("\033@\034&") || start.startsWith("SIZE ") || start.startsWith("^XA");
    }
    // 0x18xx 一般是系统服务。只额外放行打印模组有明确文档的 18F0 / 2AF1 组合。
    private static final UUID PRINTER = UUID.fromString("000018f0-0000-1000-8000-00805f9b34fb");
    private static final UUID WRITE = UUID.fromString("00002af1-0000-1000-8000-00805f9b34fb");

    static boolean printerChannel(UUID service, UUID characteristic) {
        return customService(service) || (PRINTER.equals(service) && WRITE.equals(characteristic));
    }

    static boolean customService(UUID service) {
        String uuid = service.toString();
        return !uuid.startsWith("000018") || !uuid.endsWith("-0000-1000-8000-00805f9b34fb");
    }

    static int next(int length, int offset) {
        return Math.min(length, offset + 20);
    }
}
