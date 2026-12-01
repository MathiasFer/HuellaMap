package org.huellamap.reports.application;

import org.springframework.stereotype.Component;
import org.springframework.web.server.ResponseStatusException;

import java.io.ByteArrayOutputStream;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.zip.CRC32;

import static org.springframework.http.HttpStatus.BAD_REQUEST;
import static org.springframework.http.HttpStatus.PAYLOAD_TOO_LARGE;

@Component
public class ImageSanitizer {
    private static final int MAX_BYTES = 5 * 1024 * 1024;
    private static final long MAX_PIXELS = 20_000_000L;
    private static final byte[] PNG_SIGNATURE = {(byte) 0x89, 'P', 'N', 'G', 13, 10, 26, 10};

    public SanitizedImage sanitize(byte[] input, String declaredContentType) {
        if (input == null || input.length == 0) {
            throw new ResponseStatusException(BAD_REQUEST, "An image file is required.");
        }
        if (input.length > MAX_BYTES) {
            throw new ResponseStatusException(PAYLOAD_TOO_LARGE, "Image files must not exceed 5 MiB.");
        }

        SanitizedImage image;
        if (startsWith(input, new byte[]{(byte) 0xff, (byte) 0xd8})) {
            image = sanitizeJpeg(input);
        } else if (startsWith(input, PNG_SIGNATURE)) {
            image = sanitizePng(input);
        } else if (input.length >= 12 && ascii(input, 0, 4).equals("RIFF") && ascii(input, 8, 4).equals("WEBP")) {
            image = sanitizeWebp(input);
        } else {
            throw new ResponseStatusException(BAD_REQUEST, "Only valid JPEG, PNG, and WebP images are accepted.");
        }
        if (image.width() < 1 || image.height() < 1 || (long) image.width() * image.height() > MAX_PIXELS) {
            throw new ResponseStatusException(BAD_REQUEST, "Image dimensions exceed the supported limit.");
        }
        if (declaredContentType != null && !declaredContentType.isBlank()
                && !declaredContentType.equalsIgnoreCase(image.contentType())) {
            throw new ResponseStatusException(BAD_REQUEST, "The image content type does not match its file contents.");
        }
        return image;
    }

    private SanitizedImage sanitizeJpeg(byte[] input) {
        ByteArrayOutputStream output = new ByteArrayOutputStream(input.length);
        output.write(input, 0, 2);
        int width = 0;
        int height = 0;
        int offset = 2;
        boolean foundEnd = false;
        while (offset < input.length) {
            int segmentStart = offset;
            if ((input[offset++] & 0xff) != 0xff) {
                throw invalidImage();
            }
            while (offset < input.length && (input[offset] & 0xff) == 0xff) offset++;
            if (offset >= input.length) throw invalidImage();
            int marker = input[offset++] & 0xff;
            if (marker == 0xd9 || marker == 0xda) {
                if (marker == 0xda && (input.length < 2
                        || input[input.length - 2] != (byte) 0xff
                        || input[input.length - 1] != (byte) 0xd9)) {
                    throw invalidImage();
                }
                output.write(input, segmentStart, input.length - segmentStart);
                foundEnd = true;
                break;
            }
            if (marker == 0x01 || (marker >= 0xd0 && marker <= 0xd7)) {
                output.write(input, segmentStart, offset - segmentStart);
                continue;
            }
            if (offset + 2 > input.length) throw invalidImage();
            int length = unsignedShort(input, offset);
            if (length < 2 || offset + length > input.length) throw invalidImage();
            if (isJpegStartOfFrame(marker)) {
                if (length < 7) throw invalidImage();
                height = unsignedShort(input, offset + 3);
                width = unsignedShort(input, offset + 5);
            }
            boolean metadata = marker == 0xe1 || marker == 0xfe;
            if (!metadata) output.write(input, segmentStart, offset + length - segmentStart);
            offset += length;
        }
        if (width == 0 || height == 0 || !foundEnd) throw invalidImage();
        return new SanitizedImage(output.toByteArray(), "image/jpeg", width, height);
    }

    private SanitizedImage sanitizePng(byte[] input) {
        ByteArrayOutputStream output = new ByteArrayOutputStream(input.length);
        output.write(PNG_SIGNATURE, 0, PNG_SIGNATURE.length);
        int width = 0;
        int height = 0;
        int offset = PNG_SIGNATURE.length;
        boolean foundEnd = false;
        boolean foundImageData = false;
        while (offset + 12 <= input.length) {
            long length = unsignedInt(input, offset);
            if (length > Integer.MAX_VALUE || offset + 12L + length > input.length) throw invalidImage();
            int dataStart = offset + 8;
            String type = ascii(input, offset + 4, 4);
            CRC32 crc = new CRC32();
            crc.update(input, offset + 4, Math.toIntExact(length + 4));
            if (crc.getValue() != unsignedInt(input, dataStart + Math.toIntExact(length))) {
                throw invalidImage();
            }
            if (type.equals("IHDR")) {
                if (length != 13) throw invalidImage();
                width = (int) unsignedInt(input, dataStart);
                height = (int) unsignedInt(input, dataStart + 4);
            }
            if (type.equals("IDAT")) foundImageData = true;
            if (!type.equals("eXIf") && !type.equals("tEXt") && !type.equals("zTXt") && !type.equals("iTXt")) {
                int chunkSize = Math.toIntExact(length + 12);
                output.write(input, offset, chunkSize);
            }
            offset += Math.toIntExact(length + 12);
            if (type.equals("IEND")) {
                foundEnd = true;
                break;
            }
        }
        if (!foundEnd || !foundImageData || width == 0 || height == 0) throw invalidImage();
        return new SanitizedImage(output.toByteArray(), "image/png", width, height);
    }

    private SanitizedImage sanitizeWebp(byte[] input) {
        long declaredLength = unsignedIntLittleEndian(input, 4) + 8L;
        if (declaredLength != input.length) throw invalidImage();
        ByteArrayOutputStream chunks = new ByteArrayOutputStream(input.length);
        int width = 0;
        int height = 0;
        int offset = 12;
        boolean foundFrame = false;
        while (offset + 8 <= input.length) {
            String type = ascii(input, offset, 4);
            long chunkLength = unsignedIntLittleEndian(input, offset + 4);
            long chunkEndLong = offset + 8L + chunkLength;
            if (chunkEndLong > input.length || chunkLength > Integer.MAX_VALUE) throw invalidImage();
            int chunkEnd = (int) chunkEndLong;
            int paddedEnd = chunkEnd + (int) (chunkLength & 1);
            if (paddedEnd > input.length) throw invalidImage();
            if (type.equals("VP8X")) {
                if (chunkLength < 10) throw invalidImage();
                width = 1 + unsigned24LittleEndian(input, offset + 12);
                height = 1 + unsigned24LittleEndian(input, offset + 15);
                byte[] chunk = Arrays.copyOfRange(input, offset, paddedEnd);
                chunk[8] = (byte) (chunk[8] & ~0x0c);
                chunks.write(chunk, 0, chunk.length);
            } else if (type.equals("VP8L")) {
                if (chunkLength < 5 || (input[offset + 8] & 0xff) != 0x2f) throw invalidImage();
                int b1 = input[offset + 9] & 0xff;
                int b2 = input[offset + 10] & 0xff;
                int b3 = input[offset + 11] & 0xff;
                int b4 = input[offset + 12] & 0xff;
                width = 1 + (((b2 & 0x3f) << 8) | b1);
                height = 1 + (((b4 & 0x0f) << 10) | (b3 << 2) | ((b2 & 0xc0) >> 6));
                foundFrame = true;
                chunks.write(input, offset, paddedEnd - offset);
            } else if (type.equals("VP8 ")) {
                if (chunkLength < 10 || (input[offset + 11] & 0xff) != 0x9d
                        || (input[offset + 12] & 0xff) != 0x01 || (input[offset + 13] & 0xff) != 0x2a) {
                    throw invalidImage();
                }
                width = littleEndianShort(input, offset + 14) & 0x3fff;
                height = littleEndianShort(input, offset + 16) & 0x3fff;
                foundFrame = true;
                chunks.write(input, offset, paddedEnd - offset);
            } else if (!type.equals("EXIF") && !type.equals("XMP ")) {
                chunks.write(input, offset, paddedEnd - offset);
            }
            offset = paddedEnd;
        }
        if (offset != input.length || width == 0 || height == 0 || !foundFrame) throw invalidImage();
        ByteArrayOutputStream output = new ByteArrayOutputStream(chunks.size() + 12);
        output.writeBytes("RIFF".getBytes(StandardCharsets.US_ASCII));
        writeLittleEndian(output, chunks.size() + 4);
        output.writeBytes("WEBP".getBytes(StandardCharsets.US_ASCII));
        output.writeBytes(chunks.toByteArray());
        return new SanitizedImage(output.toByteArray(), "image/webp", width, height);
    }

    private static ResponseStatusException invalidImage() {
        return new ResponseStatusException(BAD_REQUEST, "The image file is malformed or incomplete.");
    }

    private static boolean startsWith(byte[] input, byte[] prefix) {
        if (input.length < prefix.length) return false;
        for (int i = 0; i < prefix.length; i++) if (input[i] != prefix[i]) return false;
        return true;
    }

    private static int unsignedShort(byte[] input, int offset) {
        return ((input[offset] & 0xff) << 8) | (input[offset + 1] & 0xff);
    }

    private static int littleEndianShort(byte[] input, int offset) {
        return (input[offset] & 0xff) | ((input[offset + 1] & 0xff) << 8);
    }

    private static long unsignedInt(byte[] input, int offset) {
        return ((long) (input[offset] & 0xff) << 24)
                | ((long) (input[offset + 1] & 0xff) << 16)
                | ((long) (input[offset + 2] & 0xff) << 8)
                | (input[offset + 3] & 0xffL);
    }

    private static long unsignedIntLittleEndian(byte[] input, int offset) {
        return (input[offset] & 0xffL)
                | ((input[offset + 1] & 0xffL) << 8)
                | ((input[offset + 2] & 0xffL) << 16)
                | ((input[offset + 3] & 0xffL) << 24);
    }

    private static int unsigned24LittleEndian(byte[] input, int offset) {
        return (input[offset] & 0xff)
                | ((input[offset + 1] & 0xff) << 8)
                | ((input[offset + 2] & 0xff) << 16);
    }

    private static String ascii(byte[] input, int offset, int length) {
        return new String(input, offset, length, StandardCharsets.US_ASCII);
    }

    private static void writeLittleEndian(ByteArrayOutputStream output, int value) {
        output.write(value & 0xff);
        output.write((value >>> 8) & 0xff);
        output.write((value >>> 16) & 0xff);
        output.write((value >>> 24) & 0xff);
    }

    private static boolean isJpegStartOfFrame(int marker) {
        return marker >= 0xc0 && marker <= 0xcf && marker != 0xc4 && marker != 0xc8 && marker != 0xcc;
    }
}
