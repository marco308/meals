import SwiftUI

/// Lets the cook frame a photo before it becomes the recipe's single cover
/// (Q32). The crop stays in upright image pixels so the saved selection
/// matches the preview at any display size.
struct RecipePhotoCropView: View {
    @Environment(\.dismiss) private var dismiss
    let image: CGImage
    let onUse: (CGImage) -> Void

    @State private var isSquare = false
    @State private var crop: CGRect?
    @GestureState private var draggingCrop: CGRect?

    private var imageBounds: CGRect {
        CGRect(x: 0, y: 0, width: image.width, height: image.height)
    }

    var body: some View {
        NavigationStack {
            VStack {
                GeometryReader { geometry in
                    let bounds = imageBounds
                    let scale = min(geometry.size.width / bounds.width, geometry.size.height / bounds.height)
                    let frame = crop ?? bounds
                    let imageFrame = bounds.applying(CGAffineTransform(scaleX: scale, y: scale))
                    let selection = (draggingCrop ?? frame).applying(CGAffineTransform(scaleX: scale, y: scale))

                    ZStack(alignment: .topLeading) {
                        Image(decorative: image, scale: 1)
                            .resizable()
                            .frame(width: imageFrame.width, height: imageFrame.height)

                        Path { path in
                            path.addRect(imageFrame)
                            path.addRect(selection)
                        }
                        .fill(.black.opacity(0.58), style: FillStyle(eoFill: true))
                        .allowsHitTesting(false)

                        cropGrid(selection)
                            .allowsHitTesting(false)

                        Rectangle()
                            .fill(.clear)
                            .frame(width: selection.width, height: selection.height)
                            .contentShape(Rectangle())
                            .position(x: selection.midX, y: selection.midY)
                            .gesture(drag(scale: scale) { translation in
                                RecipePhotoCrop.move(frame, by: translation, inside: bounds)
                            })
                            .accessibilityElement(children: .ignore)
                            .accessibilityLabel("Crop frame")
                            .accessibilityValue("\(Int(frame.width)) by \(Int(frame.height)) pixels")
                            .accessibilityAdjustableAction { direction in
                                switch direction {
                                case .increment: resizeFrame(frame, by: 1.1)
                                case .decrement: resizeFrame(frame, by: 0.9)
                                @unknown default: break
                                }
                            }

                        ForEach(RecipePhotoCrop.Corner.allCases, id: \.self) { corner in
                            cropHandle(corner, in: selection)
                                .gesture(drag(scale: scale) { translation in
                                    RecipePhotoCrop.resize(
                                        frame, corner: corner, by: translation, inside: bounds,
                                        square: isSquare, minimum: 44 / scale
                                    )
                                })
                        }
                    }
                    .frame(width: imageFrame.width, height: imageFrame.height)
                    .coordinateSpace(name: "cropImage")
                    .position(x: geometry.size.width / 2, y: geometry.size.height / 2)
                }
                .padding(22)

                Button {
                    isSquare.toggle()
                    if isSquare { crop = RecipePhotoCrop.centeredSquare(inside: crop ?? imageBounds) }
                } label: {
                    Label(isSquare ? "Square" : "Freeform", systemImage: isSquare ? "square" : "aspectratio")
                }
                .buttonStyle(.bordered)
                .controlSize(.large)
                .accessibilityHint(isSquare ? "Switch to freeform crop" : "Switch to square crop")
            }
            .padding(.bottom)
            .frame(maxWidth: 500)
            .navigationTitle("Crop Photo")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Use Photo") {
                        let area = RecipePhotoCrop.pixelRect(crop ?? imageBounds, square: isSquare)
                            .intersection(imageBounds)
                        guard let cropped = image.cropping(to: area) else { return }
                        onUse(cropped)
                        dismiss()
                    }
                }
            }
        }
    }

    private func drag(scale: CGFloat, apply: @escaping (CGSize) -> CGRect) -> some Gesture {
        DragGesture(coordinateSpace: .named("cropImage"))
            .updating($draggingCrop) { value, frame, _ in
                frame = apply(CGSize(width: value.translation.width / scale, height: value.translation.height / scale))
            }
            .onEnded { value in
                crop = apply(CGSize(width: value.translation.width / scale, height: value.translation.height / scale))
            }
    }

    private func cropGrid(_ frame: CGRect) -> some View {
        Path { path in
            for third in [1.0 / 3.0, 2.0 / 3.0] {
                let x = frame.minX + frame.width * third
                let y = frame.minY + frame.height * third
                path.move(to: CGPoint(x: x, y: frame.minY))
                path.addLine(to: CGPoint(x: x, y: frame.maxY))
                path.move(to: CGPoint(x: frame.minX, y: y))
                path.addLine(to: CGPoint(x: frame.maxX, y: y))
            }
        }
        .stroke(.white.opacity(0.6), lineWidth: 1)
        .overlay {
            Path(frame).stroke(.white, lineWidth: 1)
        }
        .shadow(color: .black.opacity(0.6), radius: 1)
    }

    private func cropHandle(_ corner: RecipePhotoCrop.Corner, in frame: CGRect) -> some View {
        let point = corner.point(in: frame)
        let length = min(14, frame.width / 2, frame.height / 2)
        // Leave the interior draggable even when handles are close.
        let hitArea = CGSize(width: min(44, frame.width * 2 / 3), height: min(44, frame.height * 2 / 3))
        let center = CGPoint(x: hitArea.width / 2, y: hitArea.height / 2)
        return Color.clear
            .frame(width: hitArea.width, height: hitArea.height)
            .contentShape(Rectangle())
            .overlay {
                Path { path in
                    path.move(to: CGPoint(x: center.x, y: center.y - corner.vertical * length))
                    path.addLine(to: center)
                    path.addLine(to: CGPoint(x: center.x - corner.horizontal * length, y: center.y))
                }
                .stroke(.white, style: StrokeStyle(lineWidth: 3, lineCap: .round, lineJoin: .round))
                .shadow(color: .black.opacity(0.6), radius: 1)
                .allowsHitTesting(false)
            }
            .position(point)
            .accessibilityHidden(true)
    }

    private func resizeFrame(_ frame: CGRect, by factor: CGFloat) {
        let bounds = imageBounds
        let scale = min(max(factor, 1 / frame.width, 1 / frame.height),
                        bounds.width / frame.width, bounds.height / frame.height)
        let size = CGSize(width: frame.width * scale, height: frame.height * scale)
        let resized = CGRect(x: frame.midX - size.width / 2, y: frame.midY - size.height / 2,
                             width: size.width, height: size.height)
        crop = RecipePhotoCrop.move(resized, by: .zero, inside: bounds)
    }
}

/// Crop rectangles use upright image pixels so they are independent of the preview size.
enum RecipePhotoCrop {
    enum Corner: CaseIterable {
        case topLeft, topRight, bottomLeft, bottomRight

        var horizontal: CGFloat { self == .topLeft || self == .bottomLeft ? -1 : 1 }
        var vertical: CGFloat { self == .topLeft || self == .topRight ? -1 : 1 }

        func point(in frame: CGRect) -> CGPoint {
            CGPoint(x: frame.midX + horizontal * frame.width / 2,
                    y: frame.midY + vertical * frame.height / 2)
        }
    }

    static func centeredSquare(inside frame: CGRect) -> CGRect {
        let side = min(frame.width, frame.height)
        return CGRect(x: frame.midX - side / 2, y: frame.midY - side / 2, width: side, height: side)
    }

    static func pixelRect(_ frame: CGRect, square: Bool) -> CGRect {
        guard square else { return frame.integral }
        // Rounding the four edges independently can add a pixel to just one side.
        let side = max(1, floor(min(frame.width, frame.height)))
        return CGRect(x: (frame.midX - side / 2).rounded(), y: (frame.midY - side / 2).rounded(),
                      width: side, height: side)
    }

    static func move(_ frame: CGRect, by translation: CGSize, inside bounds: CGRect) -> CGRect {
        CGRect(x: max(bounds.minX, min(bounds.maxX - frame.width, frame.minX + translation.width)),
               y: max(bounds.minY, min(bounds.maxY - frame.height, frame.minY + translation.height)),
               width: frame.width, height: frame.height)
    }

    static func resize(
        _ frame: CGRect, corner: Corner, by translation: CGSize, inside bounds: CGRect,
        square: Bool, minimum: CGFloat
    ) -> CGRect {
        let x = corner.horizontal
        let y = corner.vertical
        let point = corner.point(in: frame)
        let anchor = CGPoint(x: point.x - x * frame.width, y: point.y - y * frame.height)
        let boundary = corner.point(in: bounds)
        let available = CGSize(width: x * (boundary.x - anchor.x), height: y * (boundary.y - anchor.y))
        let proposed = CGSize(width: frame.width + x * translation.width, height: frame.height + y * translation.height)

        func clamp(_ value: CGFloat, maximum: CGFloat, minimum: CGFloat) -> CGFloat {
            min(max(value, minimum), maximum)
        }

        let size: CGSize
        if square {
            let side = clamp((proposed.width + proposed.height) / 2,
                             maximum: min(available.width, available.height), minimum: minimum)
            size = CGSize(width: side, height: side)
        } else {
            size = CGSize(width: clamp(proposed.width, maximum: available.width, minimum: minimum),
                          height: clamp(proposed.height, maximum: available.height, minimum: minimum))
        }
        return CGRect(x: x < 0 ? anchor.x - size.width : anchor.x,
                      y: y < 0 ? anchor.y - size.height : anchor.y,
                      width: size.width, height: size.height)
    }
}
