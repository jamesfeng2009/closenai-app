import XCTest
import XCUIAutomation

final class ClosenAIUITests: XCTestCase {
  private var app: XCUIApplication!

  override func setUpWithError() throws {
    continueAfterFailure = false
    app = XCUIApplication()
    let language = ProcessInfo.processInfo.environment["CLOSENAI_UI_TEST_LANGUAGE"] ?? "zh-Hans"
    let locale = ProcessInfo.processInfo.environment["CLOSENAI_UI_TEST_LOCALE"] ?? "zh_CN"
    app.launchArguments = [
      "-uiTest", "YES",
      "-AppleLanguages", "(\(language))",
      "-AppleLocale", locale,
    ]
  }

  @MainActor
  func test01OnboardingDeterministicScreenshotAndGeometry() throws {
    app.launch()
    let title = app.staticTexts["onboarding-title"]
    let deadline = Date().addingTimeInterval(30)
    while !title.exists && Date() < deadline {
      let redbox = app.staticTexts["redbox-error"]
      if redbox.exists {
        XCTFail("React Native red box: \(redbox.label)")
        return
      }
      RunLoop.current.run(until: Date().addingTimeInterval(0.25))
    }
    XCTAssertTrue(title.exists, "Onboarding did not render")
    let firstGeometry = geometry()
    attachScreenshot(name: "onboarding-01-first-launch")
    attachJSON(firstGeometry, name: "onboarding-01-geometry")

    app.terminate()
    app.launch()
    XCTAssertTrue(title.waitForExistence(timeout: 30), "Onboarding did not render on second launch")
    let secondGeometry = geometry()
    attachScreenshot(name: "onboarding-01-second-launch")

    XCTAssertEqual(firstGeometry.screen, secondGeometry.screen)
    XCTAssertEqual(firstGeometry.elements, secondGeometry.elements)
  }

  @MainActor
  func test02DemoArchiveScreenshotAndScroll() throws {
    app.launch()
    let entry = app.descendants(matching: .any)["onboarding-demo-entry"].firstMatch
    XCTAssertTrue(entry.waitForExistence(timeout: 30), "Demo entry is missing")
    entry.tap()

    let demo = app.otherElements["screen-demo"]
    XCTAssertTrue(demo.waitForExistence(timeout: 10), "Demo archive did not open")
    attachScreenshot(name: "demo-01-top")
    var demoGeometry = geometry()
    demoGeometry.knownIssues = [
      "I1-01: demo-back frame starts at y=11pt, inside the status-bar region; verify safe-area and tap target before enabling return-navigation assertion."
    ]
    attachJSON(demoGeometry, name: "demo-01-geometry")

    let scroll = app.descendants(matching: .any)["demo-scroll"].firstMatch
    XCTAssertTrue(scroll.waitForExistence(timeout: 5))
    scroll.swipeUp()
    Thread.sleep(forTimeInterval: 0.4)
    attachScreenshot(name: "demo-02-scrolled")

  }

  @MainActor
  private func geometry() -> GeometrySnapshot {
    let screen = XCUIScreen.main
    let screenshot = screen.screenshot()
    let scale = Double(UIScreen.main.scale)
    let imageSize = screenshot.image.cgImage.map {
      CGSize(width: $0.width, height: $0.height)
    } ?? screenshot.image.size
    let elements = [
      "screen-onboarding": app.otherElements["screen-onboarding"],
      "onboarding-scroll": app.descendants(matching: .any)["onboarding-scroll"].firstMatch,
      "onboarding-title": app.staticTexts["onboarding-title"],
      "onboarding-start": app.descendants(matching: .any)["onboarding-start"].firstMatch,
      "onboarding-demo-entry": app.descendants(matching: .any)["onboarding-demo-entry"].firstMatch,
      "screen-demo": app.otherElements["screen-demo"],
      "demo-back": app.descendants(matching: .any)["demo-back"].firstMatch,
    ].compactMap { name, element -> ElementGeometry? in
      guard element.exists else { return nil }
      let frame = element.frame
      return ElementGeometry(
        id: name,
        x: Double(frame.minX), y: Double(frame.minY),
        width: Double(frame.width), height: Double(frame.height)
      )
    }.sorted { $0.id < $1.id }
    return GeometrySnapshot(
      timestamp: ISO8601DateFormatter().string(from: Date()),
      scale: scale,
      imageWidthPixels: Int(imageSize.width),
      imageHeightPixels: Int(imageSize.height),
      elements: elements,
      screen: ScreenGeometry(
        widthPoints: Double(app.windows.firstMatch.frame.width),
        heightPoints: Double(app.windows.firstMatch.frame.height)
      )
    )
  }

  @MainActor
  private func attachScreenshot(name: String) {
    let attachment = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
    attachment.name = name
    attachment.lifetime = .keepAlways
    add(attachment)
  }

  private func attachJSON<T: Encodable>(_ value: T, name: String) {
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
    guard let data = try? encoder.encode(value) else { return }
    let attachment = XCTAttachment(data: data, uniformTypeIdentifier: "public.json")
    attachment.name = name
    attachment.lifetime = .keepAlways
    add(attachment)
  }
}

private struct ScreenGeometry: Codable, Equatable {
  let widthPoints: Double
  let heightPoints: Double
}

private struct ElementGeometry: Codable, Equatable {
  let id: String
  let x: Double
  let y: Double
  let width: Double
  let height: Double
}

private struct GeometrySnapshot: Codable, Equatable {
  let timestamp: String
  let scale: Double
  let imageWidthPixels: Int
  let imageHeightPixels: Int
  let elements: [ElementGeometry]
  let screen: ScreenGeometry
  var knownIssues: [String] = []

  enum CodingKeys: String, CodingKey {
    case scale, imageWidthPixels, imageHeightPixels, elements, screen, knownIssues
  }

  init(from decoder: Decoder) throws {
    let values = try decoder.container(keyedBy: CodingKeys.self)
    scale = try values.decode(Double.self, forKey: .scale)
    imageWidthPixels = try values.decode(Int.self, forKey: .imageWidthPixels)
    imageHeightPixels = try values.decode(Int.self, forKey: .imageHeightPixels)
    elements = try values.decode([ElementGeometry].self, forKey: .elements)
    screen = try values.decode(ScreenGeometry.self, forKey: .screen)
    knownIssues = try values.decodeIfPresent([String].self, forKey: .knownIssues) ?? []
    timestamp = ""
  }

  func encode(to encoder: Encoder) throws {
    var container = encoder.container(keyedBy: CodingKeys.self)
    try container.encode(scale, forKey: .scale)
    try container.encode(imageWidthPixels, forKey: .imageWidthPixels)
    try container.encode(imageHeightPixels, forKey: .imageHeightPixels)
    try container.encode(elements, forKey: .elements)
    try container.encode(screen, forKey: .screen)
    try container.encode(knownIssues, forKey: .knownIssues)
  }

  init(timestamp: String, scale: Double, imageWidthPixels: Int, imageHeightPixels: Int, elements: [ElementGeometry], screen: ScreenGeometry) {
    self.timestamp = timestamp
    self.scale = scale
    self.imageWidthPixels = imageWidthPixels
    self.imageHeightPixels = imageHeightPixels
    self.elements = elements
    self.screen = screen
    self.knownIssues = []
  }
}
