import Foundation
import Vision
import CryptoKit

// Local offline verification on the developer Mac. Only pass screenshots of synthetic test orders.
let request = VNRecognizeTextRequest()
request.recognitionLevel = .accurate
request.recognitionLanguages = ["zh-Hans", "en-US"]
request.usesLanguageCorrection = false
for name in CommandLine.arguments.dropFirst() {
    let image = try Data(contentsOf:URL(fileURLWithPath:name))
    let handler = VNImageRequestHandler(data:image, options:[:])
    try handler.perform([request])
    let labels: [[String:Any]] = (request.results ?? []).compactMap { observation in
        guard let label = observation.topCandidates(1).first else { return nil }
        let box = observation.boundingBox
        return ["text":label.string, "score":label.confidence,
                "cx":box.midX, "cy":1 - box.midY]
    }
    let hash = SHA256.hash(data:image).map { String(format:"%02x",$0) }.joined()
    let result:[String:Any] = ["sha256":hash, "labels":labels,"revision":request.revision]
    let data = try JSONSerialization.data(withJSONObject:result,options:[.sortedKeys])
    print(String(decoding:data,as:UTF8.self))
}
