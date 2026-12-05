import ImageIO
import UniformTypeIdentifiers
import XCTest
@testable import Meals

/// The photo URL comes from whatever a recipe site published or the user
/// typed, so the app decides for itself what it will load.
final class RecipeImageTests: XCTestCase {
    func testAcceptsHttpAndHttps() {
        XCTAssertNotNil(RecipeImageURL.parse("https://example.com/ragu.jpg"))
        XCTAssertNotNil(RecipeImageURL.parse("http://example.com/ragu.jpg"))
    }

    func testTrimsWhitespaceAroundAPastedURL() {
        XCTAssertEqual(
            RecipeImageURL.parse("  https://example.com/ragu.jpg\n")?.absoluteString,
            "https://example.com/ragu.jpg"
        )
    }

    func testRejectsAnythingTheAppWouldNotLoad() {
        for raw in ["", "   ", "example.com/ragu.jpg", "file:///etc/passwd", "javascript:alert(1)", "https://"] {
            XCTAssertNil(RecipeImageURL.parse(raw), "\(raw) should not be loaded")
        }
        XCTAssertNil(RecipeImageURL.parse(nil))
    }

    /// The same guard decides whether "Open original recipe" gets a link:
    /// `source_url` is stored as sent, and a `Link` would hand any scheme to
    /// the system (#257).
    func testSourceLinksAreHeldToTheSameRule() {
        XCTAssertEqual(WebURL.parse("https://www.bbc.co.uk/food/recipes/x")?.host, "www.bbc.co.uk")
        for raw in ["javascript:alert(1)", "myapp://open", "file:///etc/passwd", "not a url", ""] {
            XCTAssertNil(WebURL.parse(raw), "\(raw) should not be a link")
        }
    }

    func testPhotoIncorporatesOrientationAndHonorsUploadLimits() throws {
        let displayP3 = try XCTUnwrap(CGColorSpace(name: CGColorSpace.displayP3))
        let context = try XCTUnwrap(CGContext(
            data: nil, width: 2_400, height: 1_200, bitsPerComponent: 8, bytesPerRow: 0,
            space: displayP3, bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue
        ))
        let input = NSMutableData()
        let destination = try XCTUnwrap(
            CGImageDestinationCreateWithData(input, UTType.jpeg.identifier as CFString, 1, nil)
        )
        CGImageDestinationAddImage(destination, try XCTUnwrap(context.makeImage()), [
            kCGImagePropertyOrientation: 6
        ] as CFDictionary)
        XCTAssertTrue(CGImageDestinationFinalize(destination))

        let upright = try RecipePhoto.open(input as Data)
        XCTAssertEqual(upright.width, 1_200)
        XCTAssertEqual(upright.height, 2_400)

        let jpeg = try RecipePhoto.jpeg(upright, maxBytes: 1_048_576)
        let saved = try RecipePhoto.open(jpeg)
        XCTAssertEqual(saved.width, 800)
        XCTAssertEqual(saved.height, 1_600)
        XCTAssertEqual(saved.colorSpace?.name, displayP3.name)

        let tightLimit = 3_000
        let reduced = try RecipePhoto.jpeg(upright, maxBytes: tightLimit)
        XCTAssertLessThanOrEqual(reduced.count, tightLimit)
        XCTAssertLessThan(try RecipePhoto.open(reduced).height, 1_600)
    }

    func testFreeformCropMovesOnlyTheDraggedEdgesAndStaysInsidePhoto() {
        let bounds = CGRect(x: 0, y: 0, width: 1_200, height: 800)
        let crop = RecipePhotoCrop.resize(
            bounds, corner: .topLeft, by: CGSize(width: 200, height: 50),
            inside: bounds, square: false, minimum: 40
        )
        XCTAssertEqual(crop, CGRect(x: 200, y: 50, width: 1_000, height: 750))
        let moved = RecipePhotoCrop.move(crop, by: CGSize(width: -500, height: -500), inside: bounds)
        XCTAssertEqual(moved, CGRect(x: 0, y: 0, width: 1_000, height: 750))
    }

    func testSquareCropStaysSquareDuringResizeAndPixelRounding() {
        let bounds = CGRect(x: 0, y: 0, width: 1_201, height: 800)
        let frame = RecipePhotoCrop.centeredSquare(inside: bounds)
        XCTAssertEqual(frame, CGRect(x: 200.5, y: 0, width: 800, height: 800))
        let crop = RecipePhotoCrop.resize(
            frame, corner: .bottomRight, by: CGSize(width: -230, height: -60),
            inside: bounds, square: true, minimum: 40
        )
        XCTAssertEqual(crop.origin, frame.origin)
        XCTAssertLessThan(crop.width, frame.width)
        let pixels = RecipePhotoCrop.pixelRect(crop, square: true)
        XCTAssertEqual(pixels.width, pixels.height)
        XCTAssertTrue(bounds.contains(pixels))
    }
}
