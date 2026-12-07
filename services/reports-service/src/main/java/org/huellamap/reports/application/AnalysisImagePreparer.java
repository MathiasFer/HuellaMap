package org.huellamap.reports.application;

import org.springframework.stereotype.Component;
import org.springframework.web.server.ResponseStatusException;

import javax.imageio.ImageIO;
import javax.imageio.stream.MemoryCacheImageInputStream;
import javax.imageio.stream.MemoryCacheImageOutputStream;
import java.awt.Color;
import java.awt.RenderingHints;
import java.awt.image.BufferedImage;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;

import static org.springframework.http.HttpStatus.BAD_REQUEST;

@Component
class AnalysisImagePreparer {
    private static final int MAX_INPUT_DIMENSION = 8192;
    private static final long MAX_PIXELS = 20_000_000;
    private static final int MAX_OUTPUT_DIMENSION = 1024;

    SanitizedImage prepare(SanitizedImage image) {
        try (var input = new MemoryCacheImageInputStream(new ByteArrayInputStream(image.content()))) {
            var readers = ImageIO.getImageReaders(input);
            if (!readers.hasNext()) throw invalidImage();
            var reader = readers.next();
            try {
                reader.setInput(input, true, true);
                int width = reader.getWidth(0);
                int height = reader.getHeight(0);
                if (width < 1 || height < 1 || width > MAX_INPUT_DIMENSION || height > MAX_INPUT_DIMENSION
                        || (long) width * height > MAX_PIXELS || width != image.width() || height != image.height()) {
                    throw invalidImage();
                }
                var params = reader.getDefaultReadParam();
                int sample = Math.max(1, Math.max(width, height) / MAX_OUTPUT_DIMENSION);
                if (sample > 1) params.setSourceSubsampling(sample, sample, 0, 0);
                BufferedImage decoded = reader.read(0, params);
                if (decoded == null) throw invalidImage();
                double scale = Math.min(1.0, (double) MAX_OUTPUT_DIMENSION / Math.max(width, height));
                var resized = new BufferedImage(Math.max(1, (int) (width * scale)),
                        Math.max(1, (int) (height * scale)), BufferedImage.TYPE_INT_RGB);
                var graphics = resized.createGraphics();
                try {
                    graphics.setRenderingHint(RenderingHints.KEY_INTERPOLATION, RenderingHints.VALUE_INTERPOLATION_BILINEAR);
                    graphics.drawImage(decoded, 0, 0, resized.getWidth(), resized.getHeight(), Color.WHITE, null);
                } finally {
                    graphics.dispose();
                    decoded.flush();
                }
                var bytes = new ByteArrayOutputStream();
                try (var output = new MemoryCacheImageOutputStream(bytes)) {
                    if (!ImageIO.write(resized, "jpeg", output)) throw invalidImage();
                }
                return new SanitizedImage(bytes.toByteArray(), "image/jpeg", resized.getWidth(), resized.getHeight());
            } finally {
                reader.dispose();
            }
        } catch (IOException | IllegalArgumentException | IndexOutOfBoundsException exception) {
            throw invalidImage();
        }
    }

    private static ResponseStatusException invalidImage() {
        return new ResponseStatusException(BAD_REQUEST, "The photograph could not be decoded for analysis.");
    }
}
