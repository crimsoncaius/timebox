import Testing
import UIKit
@testable import Timebox

@MainActor struct SessionPrivacyTests {
    @Test func coverStaysAbovePresentedContentAndLeavesWithAccount() throws {
        let scene = try #require(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first)
        let window = UIWindow(windowScene: scene)
        let host = SessionPrivacyCover.Anchor()
        window.addSubview(host)
        let editor = UIView()
        window.addSubview(editor)
        host.conceal()
        let cover = try #require(window.subviews.last)
        #expect(cover.accessibilityIdentifier == "account.privacyCover")
        #expect(cover.isOpaque && cover.accessibilityViewIsModal)
        #expect(cover.frame == window.bounds)
        host.conceal()
        #expect(window.subviews.filter { $0 === cover }.count == 1)
        host.reveal()
        #expect(window.subviews.last === editor)
        host.conceal()
        host.removeFromSuperview()
        #expect(cover.superview == nil)
    }
}
