import CoreGraphics
import Foundation
import ImageIO
import UniformTypeIdentifiers

/// Prepares a selected recipe cover for upload (Q32). The server strips the
/// orientation tag, so decoding applies it to the pixels. Redrawing sizes
/// those upright pixels for a fresh JPEG that fits the server's byte limit.
enum RecipePhoto {
    enum Failure: LocalizedError {
        case unreadable, tooLarge

        var errorDescription: String? {
            switch self {
            case .unreadable: "Couldn’t open this photo. Try choosing another one."
            case .tooLarge: "This photo can’t fit within the server’s upload limit. Try another photo."
            }
        }
    }

    static func open(_ data: Data) throws -> CGImage {
        guard let source = CGImageSourceCreateWithData(data as CFData, nil),
              let image = CGImageSourceCreateThumbnailAtIndex(source, 0, [
                kCGImageSourceCreateThumbnailFromImageAlways: true,
                kCGImageSourceCreateThumbnailWithTransform: true,
                kCGImageSourceThumbnailMaxPixelSize: 3_200
              ] as CFDictionary)
        else { throw Failure.unreadable }
        return image
    }

    static func jpeg(_ image: CGImage, maxBytes: Int) throws -> Data {
        var longestSide = min(max(image.width, image.height), 1_600)
        while longestSide > 0 {
            let resized = try redraw(image, longestSide: longestSide)
            for quality in [0.8, 0.65, 0.5] {
                let bytes = NSMutableData()
                guard let destination = CGImageDestinationCreateWithData(
                    bytes, UTType.jpeg.identifier as CFString, 1, nil
                ) else { throw Failure.unreadable }
                CGImageDestinationAddImage(destination, resized, [
                    kCGImageDestinationLossyCompressionQuality: quality
                ] as CFDictionary)
                guard CGImageDestinationFinalize(destination) else { throw Failure.unreadable }
                if bytes.length <= maxBytes { return bytes as Data }
            }
            // Retry at a smaller size if quality alone cannot meet the cap.
            longestSide = Int(Double(longestSide) * 0.75)
        }
        throw Failure.tooLarge
    }

    private static func redraw(_ image: CGImage, longestSide: Int) throws -> CGImage {
        let scale = Double(longestSide) / Double(max(image.width, image.height))
        let width = max(1, Int((Double(image.width) * scale).rounded()))
        let height = max(1, Int((Double(image.height) * scale).rounded()))
        let sourceSpace = image.colorSpace.flatMap { $0.model == .rgb ? $0 : nil }
        guard let space = sourceSpace ?? CGColorSpace(name: CGColorSpace.sRGB),
              let context = CGContext(
            data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0,
            space: space, bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue
        ) else { throw Failure.unreadable }
        let bounds = CGRect(x: 0, y: 0, width: width, height: height)
        context.setFillColor(gray: 1, alpha: 1)
        context.fill(bounds)
        context.interpolationQuality = .high
        context.draw(image, in: bounds)
        guard let resized = context.makeImage() else { throw Failure.unreadable }
        return resized
    }
}

