import SwiftUI
import Capacitor

/// 整个 App 就是这一层：半原生外壳（原生导航栏、标签栏）里装着共用的页面，见 NativeBars.swift
public struct CapacitorView: UIViewControllerRepresentable {
    public func makeUIViewController(context: Context) -> UIViewController {
        ShellViewController()
    }

    public func updateUIViewController(_ vc: UIViewController, context: Context) {}
}
