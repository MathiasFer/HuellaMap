package org.huellamap.reports.application;

import org.junit.jupiter.api.Test;
import org.springframework.web.server.ResponseStatusException;

import java.io.ByteArrayOutputStream;
import java.nio.charset.StandardCharsets;
import java.util.zip.CRC32;
import java.util.zip.DeflaterOutputStream;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertFalse;

class ImageSanitizerTest {
    private final ImageSanitizer sanitizer = new ImageSanitizer();

    @Test
    void stripsExifAndTextFromPng() {
        byte[] source = pngWithMetadata();

        SanitizedImage clean = sanitizer.sanitize(source, "image/png");

        assertEquals("image/png", clean.contentType());
        assertEquals(1, clean.width());
        assertEquals(1, clean.height());
        assertFalse(new String(clean.content(), StandardCharsets.ISO_8859_1).contains("secret-location"));
        assertFalse(new String(clean.content(), StandardCharsets.ISO_8859_1).contains("eXIf"));
    }

    @Test
    void stripsExifFromJpegAndRejectsMimeMismatch() {
        byte[] source = jpegWithExif();

        SanitizedImage clean = sanitizer.sanitize(source, "image/jpeg");

        assertEquals("image/jpeg", clean.contentType());
        assertEquals(1, clean.width());
        assertFalse(new String(clean.content(), StandardCharsets.ISO_8859_1).contains("Exif"));
        assertThrows(ResponseStatusException.class, () -> sanitizer.sanitize(source, "image/png"));
    }

    @Test
    void stripsExifAndXmpChunksFromWebp() {
        byte[] source = webpWithMetadata();

        SanitizedImage clean = sanitizer.sanitize(source, "image/webp");

        assertEquals("image/webp", clean.contentType());
        assertEquals(1, clean.width());
        assertEquals(1, clean.height());
        assertFalse(new String(clean.content(), StandardCharsets.ISO_8859_1).contains("EXIF"));
        assertFalse(new String(clean.content(), StandardCharsets.ISO_8859_1).contains("XMP "));
        assertEquals(clean.content().length - 8, littleEndianInt(clean.content(), 4));
    }

    @Test
    void rejectsMalformedAndOversizedImages() {
        assertThrows(ResponseStatusException.class, () -> sanitizer.sanitize("not-image".getBytes(), null));
        assertThrows(ResponseStatusException.class, () -> sanitizer.sanitize(new byte[5 * 1024 * 1024 + 1], null));
    }

    private static byte[] pngWithMetadata() {
        ByteArrayOutputStream output = new ByteArrayOutputStream();
        output.writeBytes(new byte[]{(byte) 0x89, 'P', 'N', 'G', 13, 10, 26, 10});
        byte[] header = {0, 0, 0, 1, 0, 0, 0, 1, 8, 2, 0, 0, 0};
        writePngChunk(output, "IHDR", header);
        writePngChunk(output, "eXIf", "GPS".getBytes(StandardCharsets.US_ASCII));
        writePngChunk(output, "tEXt", "comment\0secret-location".getBytes(StandardCharsets.ISO_8859_1));
        ByteArrayOutputStream pixels = new ByteArrayOutputStream();
        try (DeflaterOutputStream compressed = new DeflaterOutputStream(pixels)) {
            compressed.write(new byte[]{0, 0, 0, 0});
        } catch (java.io.IOException exception) {
            throw new IllegalStateException(exception);
        }
        writePngChunk(output, "IDAT", pixels.toByteArray());
        writePngChunk(output, "IEND", new byte[0]);
        return output.toByteArray();
    }

    private static void writePngChunk(ByteArrayOutputStream output, String name, byte[] data) {
        writeInt(output, data.length);
        byte[] type = name.getBytes(StandardCharsets.US_ASCII);
        output.writeBytes(type);
        output.writeBytes(data);
        CRC32 crc = new CRC32();
        crc.update(type);
        crc.update(data);
        writeInt(output, (int) crc.getValue());
    }

    private static byte[] jpegWithExif() {
        return new byte[]{
                (byte) 0xff, (byte) 0xd8,
                (byte) 0xff, (byte) 0xe1, 0, 8, 'E', 'x', 'i', 'f', 0, 0,
                (byte) 0xff, (byte) 0xc0, 0, 11, 8, 0, 1, 0, 1, 1, 1, 0x11, 0,
                (byte) 0xff, (byte) 0xda, 0, 2,
                (byte) 0xff, (byte) 0xd9
        };
    }

    private static byte[] webpWithMetadata() {
        ByteArrayOutputStream chunks = new ByteArrayOutputStream();
        byte[] vp8x = new byte[10];
        vp8x[0] = 0x0c;
        writeWebpChunk(chunks, "VP8X", vp8x);
        writeWebpChunk(chunks, "VP8L", new byte[]{0x2f, 0, 0, 0, 0});
        writeWebpChunk(chunks, "EXIF", "GPS!".getBytes(StandardCharsets.US_ASCII));
        writeWebpChunk(chunks, "XMP ", "private".getBytes(StandardCharsets.US_ASCII));
        ByteArrayOutputStream output = new ByteArrayOutputStream();
        output.writeBytes("RIFF".getBytes(StandardCharsets.US_ASCII));
        writeLittleEndian(output, chunks.size() + 4);
        output.writeBytes("WEBP".getBytes(StandardCharsets.US_ASCII));
        output.writeBytes(chunks.toByteArray());
        return output.toByteArray();
    }

    private static void writeWebpChunk(ByteArrayOutputStream output, String name, byte[] data) {
        output.writeBytes(name.getBytes(StandardCharsets.US_ASCII));
        writeLittleEndian(output, data.length);
        output.writeBytes(data);
        if ((data.length & 1) != 0) output.write(0);
    }

    private static void writeInt(ByteArrayOutputStream output, int value) {
        output.write((value >>> 24) & 0xff);
        output.write((value >>> 16) & 0xff);
        output.write((value >>> 8) & 0xff);
        output.write(value & 0xff);
    }

    private static void writeLittleEndian(ByteArrayOutputStream output, int value) {
        output.write(value & 0xff);
        output.write((value >>> 8) & 0xff);
        output.write((value >>> 16) & 0xff);
        output.write((value >>> 24) & 0xff);
    }

    private static int littleEndianInt(byte[] input, int offset) {
        return (input[offset] & 0xff)
                | ((input[offset + 1] & 0xff) << 8)
                | ((input[offset + 2] & 0xff) << 16)
                | ((input[offset + 3] & 0xff) << 24);
    }
}
