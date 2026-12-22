import CoreGraphics
import ImageIO
import UniformTypeIdentifiers

// Turing 桌宠应用图标：用 CoreGraphics 直接绘制 1024×1024 PNG。
// 用法：swiftc -swift-version 5 render.swift -o render && ./render out.png
// 输出为不透明、满幅的方块：macOS 26 会自动裁出圆角并加阴影；带透明边或阴影的
// 图标会被系统缩小并放到灰色底板上（灰色“监狱”）。
let size = 1024
let colorSpace = CGColorSpace(name: CGColorSpace.sRGB)!
let ctx = CGContext(data: nil, width: size, height: size, bitsPerComponent: 8,
                    bytesPerRow: 0, space: colorSpace,
                    bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
ctx.translateBy(x: 0, y: CGFloat(size))
ctx.scaleBy(x: 1, y: -1)
// 原始绘制坐标里图标本体是 824×824（100…924），这里放大铺满 1024 画布。
ctx.translateBy(x: 512, y: 512)
ctx.scaleBy(x: 1024.0 / 824.0, y: 1024.0 / 824.0)
ctx.translateBy(x: -512, y: -512)
ctx.setAllowsAntialiasing(true)
ctx.setShouldAntialias(true)
ctx.interpolationQuality = .high

func color(_ hex: UInt32, _ alpha: CGFloat = 1) -> CGColor {
    let r = CGFloat((hex >> 16) & 0xFF) / 255
    let g = CGFloat((hex >> 8) & 0xFF) / 255
    let b = CGFloat(hex & 0xFF) / 255
    return CGColor(colorSpace: colorSpace, components: [r, g, b, alpha])!
}

func fill(_ path: CGPath, _ c: CGColor) {
    ctx.addPath(path); ctx.setFillColor(c); ctx.fillPath()
}

func stroke(_ path: CGPath, _ c: CGColor, _ width: CGFloat) {
    ctx.addPath(path); ctx.setStrokeColor(c); ctx.setLineWidth(width)
    ctx.setLineCap(.round); ctx.setLineJoin(.round); ctx.strokePath()
}

func ellipse(_ rect: CGRect) -> CGPath { CGPath(ellipseIn: rect, transform: nil) }

func line(_ a: CGPoint, _ b: CGPoint) -> CGPath {
    let p = CGMutablePath(); p.move(to: a); p.addLine(to: b); return p
}

// 1. 不透明的满幅背景渐变（裁切圆角由系统完成）。
let bg = CGGradient(colorsSpace: colorSpace,
                    colors: [color(0xFBF9FF), color(0xF1ECFF), color(0xE2D7FF)] as CFArray,
                    locations: [0, 0.55, 1])!
ctx.drawLinearGradient(bg, start: CGPoint(x: 512, y: 100), end: CGPoint(x: 512, y: 924),
                       options: [.drawsBeforeStartLocation, .drawsAfterEndLocation])

let glow = CGGradient(colorsSpace: colorSpace,
                      colors: [color(0xFFFFFF, 0.95), color(0xFFFFFF, 0.35), color(0xFFFFFF, 0)] as CFArray,
                      locations: [0, 0.55, 1])!
ctx.drawRadialGradient(glow, startCenter: CGPoint(x: 512, y: 470), startRadius: 0,
                       endCenter: CGPoint(x: 512, y: 470), endRadius: 430, options: [])

// soft violet halo ring behind the cat
let halo = CGGradient(colorsSpace: colorSpace,
                      colors: [color(0xC9B6FF, 0.0), color(0xC9B6FF, 0.30), color(0xC9B6FF, 0.0)] as CFArray,
                      locations: [0, 0.5, 1])!
ctx.drawRadialGradient(halo, startCenter: CGPoint(x: 512, y: 520), startRadius: 180,
                       endCenter: CGPoint(x: 512, y: 520), endRadius: 420, options: [])

// 3. Ears.
func earPath(_ mirror: Bool) -> CGPath {
    func x(_ v: CGFloat) -> CGFloat { mirror ? 1024 - v : v }
    let p = CGMutablePath()
    p.move(to: CGPoint(x: x(258), y: 560))
    p.addCurve(to: CGPoint(x: x(322), y: 262),
               control1: CGPoint(x: x(248), y: 440), control2: CGPoint(x: x(274), y: 330))
    p.addCurve(to: CGPoint(x: x(488), y: 372),
               control1: CGPoint(x: x(350), y: 238), control2: CGPoint(x: x(424), y: 320))
    p.closeSubpath()
    return p
}
func innerEarPath(_ mirror: Bool) -> CGPath {
    func x(_ v: CGFloat) -> CGFloat { mirror ? 1024 - v : v }
    let p = CGMutablePath()
    p.move(to: CGPoint(x: x(315), y: 492))
    p.addCurve(to: CGPoint(x: x(338), y: 318),
               control1: CGPoint(x: x(306), y: 430), control2: CGPoint(x: x(316), y: 362))
    p.addCurve(to: CGPoint(x: x(447), y: 390),
               control1: CGPoint(x: x(368), y: 300), control2: CGPoint(x: x(412), y: 348))
    p.closeSubpath()
    return p
}
for mirror in [false, true] {
    ctx.saveGState()
    ctx.setShadow(offset: CGSize(width: 0, height: 14), blur: 26, color: color(0x5A3A96, 0.22))
    fill(earPath(mirror), color(0xF2A24A))
    ctx.restoreGState()
    fill(innerEarPath(mirror), color(0xFFD9A6))
}

// 4. Head.
let head = CGMutablePath()
head.move(to: CGPoint(x: 512, y: 300))
head.addCurve(to: CGPoint(x: 752, y: 500),
              control1: CGPoint(x: 652, y: 296), control2: CGPoint(x: 760, y: 385))
head.addCurve(to: CGPoint(x: 512, y: 742),
              control1: CGPoint(x: 764, y: 630), control2: CGPoint(x: 660, y: 742))
head.addCurve(to: CGPoint(x: 272, y: 500),
              control1: CGPoint(x: 364, y: 742), control2: CGPoint(x: 260, y: 630))
head.addCurve(to: CGPoint(x: 512, y: 300),
              control1: CGPoint(x: 264, y: 385), control2: CGPoint(x: 372, y: 296))
head.closeSubpath()

ctx.saveGState()
ctx.setShadow(offset: CGSize(width: 0, height: 16), blur: 30, color: color(0x5A3A96, 0.20))
fill(head, color(0xF3A54E))
ctx.restoreGState()

// forehead tabby stripes, clipped to the head
ctx.saveGState()
ctx.addPath(head); ctx.clip()
let stripe = color(0xD9802E, 0.85)
stroke(line(CGPoint(x: 512, y: 306), CGPoint(x: 512, y: 372)), stripe, 30)
stroke(line(CGPoint(x: 456, y: 314), CGPoint(x: 462, y: 362)), stripe, 26)
stroke(line(CGPoint(x: 568, y: 314), CGPoint(x: 562, y: 362)), stripe, 26)
ctx.restoreGState()

// 5. Cream muzzle / lower face.
let muzzle = CGMutablePath()
muzzle.move(to: CGPoint(x: 512, y: 516))
muzzle.addCurve(to: CGPoint(x: 700, y: 624),
                control1: CGPoint(x: 604, y: 516), control2: CGPoint(x: 700, y: 562))
muzzle.addCurve(to: CGPoint(x: 512, y: 750),
                control1: CGPoint(x: 700, y: 698), control2: CGPoint(x: 620, y: 750))
muzzle.addCurve(to: CGPoint(x: 324, y: 624),
                control1: CGPoint(x: 404, y: 750), control2: CGPoint(x: 324, y: 698))
muzzle.addCurve(to: CGPoint(x: 512, y: 516),
                control1: CGPoint(x: 324, y: 562), control2: CGPoint(x: 420, y: 516))
muzzle.closeSubpath()
ctx.saveGState()
ctx.addPath(muzzle); ctx.clip()
let cream = CGGradient(colorsSpace: colorSpace,
                       colors: [color(0xFFF2DE), color(0xFBE4C8)] as CFArray, locations: [0, 1])!
ctx.drawLinearGradient(cream, start: CGPoint(x: 512, y: 470), end: CGPoint(x: 512, y: 750), options: [])
ctx.restoreGState()

// 6. Blush.
fill(ellipse(CGRect(x: 330, y: 556, width: 86, height: 46)), color(0xF07E7B, 0.42))
fill(ellipse(CGRect(x: 608, y: 556, width: 86, height: 46)), color(0xF07E7B, 0.42))

// 7. Whiskers.
let whisker = color(0xFFF7EC, 0.96)
for (index, dy) in [(-26.0), (0.0), (26.0)].enumerated() {
    let spread = CGFloat(index - 1) * 14
    stroke(line(CGPoint(x: 392, y: 596 + dy * 0.5), CGPoint(x: 236 + spread, y: 566 + dy * 1.7)), whisker, 9)
    stroke(line(CGPoint(x: 632, y: 596 + dy * 0.5), CGPoint(x: 788 - spread, y: 566 + dy * 1.7)), whisker, 9)
}

// 8. Eyes.
let eyeColor = color(0x34262B)
for cx in [432.0, 592.0] {
    fill(ellipse(CGRect(x: cx - 25, y: 482, width: 50, height: 58)), eyeColor)
    fill(ellipse(CGRect(x: cx - 13, y: 492, width: 15, height: 15)), color(0xFFFFFF, 0.96))
    fill(ellipse(CGRect(x: cx + 3, y: 513, width: 7, height: 7)), color(0xFFFFFF, 0.55))
}

// 9. Nose and mouth.
let nose = CGMutablePath()
nose.move(to: CGPoint(x: 495, y: 558))
nose.addQuadCurve(to: CGPoint(x: 529, y: 558), control: CGPoint(x: 512, y: 550))
nose.addQuadCurve(to: CGPoint(x: 512, y: 578), control: CGPoint(x: 522, y: 574))
nose.addQuadCurve(to: CGPoint(x: 495, y: 558), control: CGPoint(x: 502, y: 574))
nose.closeSubpath()
fill(nose, color(0x4A2E28))

let mouthLeft = CGMutablePath()
mouthLeft.move(to: CGPoint(x: 512, y: 578))
mouthLeft.addCurve(to: CGPoint(x: 475, y: 612),
                   control1: CGPoint(x: 512, y: 600), control2: CGPoint(x: 490, y: 614))
let mouthRight = CGMutablePath()
mouthRight.move(to: CGPoint(x: 512, y: 578))
mouthRight.addCurve(to: CGPoint(x: 549, y: 612),
                    control1: CGPoint(x: 512, y: 600), control2: CGPoint(x: 534, y: 614))
stroke(mouthLeft, color(0x4A2E28), 8)
stroke(mouthRight, color(0x4A2E28), 8)

// 10. Sparkles.
func sparkle(_ center: CGPoint, _ radius: CGFloat, _ c: CGColor) {
    let p = CGMutablePath()
    let waist = radius * 0.18
    p.move(to: CGPoint(x: center.x, y: center.y - radius))
    p.addQuadCurve(to: CGPoint(x: center.x + radius, y: center.y), control: CGPoint(x: center.x + waist, y: center.y - waist))
    p.addQuadCurve(to: CGPoint(x: center.x, y: center.y + radius), control: CGPoint(x: center.x + waist, y: center.y + waist))
    p.addQuadCurve(to: CGPoint(x: center.x - radius, y: center.y), control: CGPoint(x: center.x - waist, y: center.y + waist))
    p.addQuadCurve(to: CGPoint(x: center.x, y: center.y - radius), control: CGPoint(x: center.x - waist, y: center.y - waist))
    p.closeSubpath()
    fill(p, c)
}
sparkle(CGPoint(x: 778, y: 300), 44, color(0xFFFFFF, 0.95))
sparkle(CGPoint(x: 840, y: 372), 18, color(0xFFFFFF, 0.8))
sparkle(CGPoint(x: 242, y: 744), 34, color(0xFFFFFF, 0.9))
sparkle(CGPoint(x: 196, y: 688), 15, color(0xFFFFFF, 0.75))

let image = ctx.makeImage()!
let url = URL(fileURLWithPath: CommandLine.arguments[1])
let dest = CGImageDestinationCreateWithURL(url as CFURL, UTType.png.identifier as CFString, 1, nil)!
CGImageDestinationAddImage(dest, image, nil)
CGImageDestinationFinalize(dest)
