package com.erp2.app;

import java.io.ByteArrayOutputStream;
import java.nio.charset.Charset;
import java.util.List;

/** ESC/POS 中文模式。只允许普通文本，换行、初始化和进纸由这里生成。 */
final class Receipt {
    private static final Charset GBK = Charset.forName("GBK");

    static byte[] encode(List<String> lines, int width) {
        if (width != 32 && width != 48) throw new IllegalArgumentException();
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        out.write(27); out.write('@');
        out.write(28); out.write('&');
        for (String line : lines) {
            int col = 0;
            byte[] bytes = line.replaceAll("[\\p{Cc}\\p{Cf}]", " ").getBytes(GBK);
            for (int i = 0; i < bytes.length;) {
                int n = bytes[i] < 0 && i + 1 < bytes.length ? 2 : 1;
                if (col + n > width) {
                    out.write(10);
                    col = 0;
                }
                out.write(bytes, i, n);
                col += n;
                i += n;
            }
            out.write(10);
        }
        out.write(10); out.write(10); out.write(10);
        // GS r 1 排在正文和进纸之后。支持该指令的打印机处理到此才返回纸张状态。
        out.write(29); out.write('r'); out.write(1);
        return out.toByteArray();
    }

    static boolean paperPresent(int status) {
        return status == 0 || status == 3; // 充足或即将用完。无纸、未知回复和 EOF 交给人核对。
    }
}
