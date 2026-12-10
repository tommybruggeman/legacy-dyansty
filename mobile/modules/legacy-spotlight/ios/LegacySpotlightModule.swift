import CoreSpotlight
import ExpoModulesCore
import UniformTypeIdentifiers

// iPhone home-screen search only matches an installed app by the name under its icon ("Legacy").
// One Core Spotlight item, with its own keywords, makes the app show up for other words too.
// It has no thumbnail, so search shows it with the app icon; tapping it just opens the app.
public class LegacySpotlightModule: Module {
  public func definition() -> ModuleDefinition {
    Name("LegacySpotlight")

    AsyncFunction("indexApp") { (id: String, title: String, details: String, keywords: [String], promise: Promise) in
      let attributes = CSSearchableItemAttributeSet(contentType: UTType.content)
      attributes.title = title
      attributes.displayName = title
      attributes.contentDescription = details
      attributes.keywords = keywords
      let item = CSSearchableItem(uniqueIdentifier: id, domainIdentifier: "app", attributeSet: attributes)
      item.expirationDate = Date.distantFuture
      CSSearchableIndex.default().indexSearchableItems([item]) { error in
        if let error = error {
          promise.reject("ERR_SPOTLIGHT", error.localizedDescription)
        } else {
          promise.resolve(nil)
        }
      }
    }
  }
}
