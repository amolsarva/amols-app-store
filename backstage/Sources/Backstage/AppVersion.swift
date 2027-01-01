import Foundation

/// "0.10.1" > "0.9". Missing parts count as 0, so "1.2" == "1.2.0". Anything after the digits is ignored.
enum AppVersion {
    static func parts(_ v: String) -> [Int] {
        v.split(separator: ".").map { Int($0.prefix { $0.isNumber }) ?? 0 }
    }

    /// -1, 0 or 1, like <, == and >.
    static func compare(_ a: String, _ b: String) -> Int {
        let x = parts(a), y = parts(b)
        for i in 0..<max(x.count, y.count) {
            let l = i < x.count ? x[i] : 0, r = i < y.count ? y[i] : 0
            if l != r { return l < r ? -1 : 1 }
        }
        return 0
    }
}
