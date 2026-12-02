import CoreGraphics
import Foundation
import Vision

let arguments = CommandLine.arguments
guard arguments.count == 4,
      let firstPage = Int(arguments[2]), let lastPage = Int(arguments[3]),
      let document = CGPDFDocument(URL(fileURLWithPath: arguments[1]) as CFURL),
      firstPage >= 1, firstPage <= lastPage, lastPage <= document.numberOfPages else {
    FileHandle.standardError.write(Data("Usage: textbook-ocr PDF FIRST_PAGE LAST_PAGE\n".utf8))
    exit(2)
}

struct Line: Encodable {
    let text: String
    let confidence: Float
    let box: [CGFloat]
}

struct Page: Encodable {
    let pdf_page: Int
    let lines: [Line]
}

let encoder = JSONEncoder()
encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]

func recognize(_ page: CGPDFPage) throws -> [Line] {
    let bounds = page.getBoxRect(.cropBox)
    let width = 1800
    let height = Int(ceil(CGFloat(width) * bounds.height / bounds.width))
    guard let context = CGContext(
        data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0,
        space: CGColorSpaceCreateDeviceRGB(),
        bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue
    ) else { throw CocoaError(.fileReadUnknown) }
    let target = CGRect(x: 0, y: 0, width: width, height: height)
    context.setFillColor(red: 1, green: 1, blue: 1, alpha: 1)
    context.fill(target)
    context.concatenate(page.getDrawingTransform(.cropBox, rect: target, rotate: 0,
                                                  preserveAspectRatio: true))
    context.drawPDFPage(page)
    guard let image = context.makeImage() else { throw CocoaError(.fileReadUnknown) }

    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.recognitionLanguages = ["zh-Hans", "en-US"]
    request.usesLanguageCorrection = true
    request.minimumTextHeight = 0.004
    try VNImageRequestHandler(cgImage: image).perform([request])
    return (request.results ?? []).compactMap { observation in
        guard let candidate = observation.topCandidates(1).first else { return nil }
        let box = observation.boundingBox
        return Line(text: candidate.string, confidence: candidate.confidence,
                    box: [box.minX, 1 - box.maxY, box.width, box.height])
    }
}

for number in firstPage...lastPage {
    try autoreleasepool {
        guard let page = document.page(at: number) else { throw CocoaError(.fileReadCorruptFile) }
        let data = try encoder.encode(Page(pdf_page: number, lines: recognize(page)))
        FileHandle.standardOutput.write(data + Data([10]))
    }
}
