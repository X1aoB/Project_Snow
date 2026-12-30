package com.projectsnow.mobile

import android.content.pm.ApplicationInfo
import android.content.pm.PackageInfo
import android.content.pm.PackageManager
import org.json.JSONObject
import java.io.File
import java.io.InputStream
import java.security.MessageDigest

internal data class InstalledVersion(val product: String, val code: Long, val certificate: String) {
    fun accepts(next: InstalledVersion): Boolean = product == next.product && next.code > code &&
        certificate.isNotEmpty() && next.certificate == certificate

    companion object {
        fun resolve(info: PackageInfo): InstalledVersion {
            val signer = checkNotNull(info.signingInfo?.apkContentsSigners?.singleOrNull())
            val certificate = MessageDigest.getInstance("SHA-256").digest(signer.toByteArray()).hex()
            return InstalledVersion(info.packageName, info.longVersionCode, certificate)
        }

        @Suppress("DEPRECATION")
        fun current(pm: PackageManager): InstalledVersion =
            resolve(pm.getPackageInfo(BuildConfig.APPLICATION_ID, PackageManager.GET_SIGNING_CERTIFICATES))
    }
}

private fun ByteArray.hex() = joinToString("") { (it.toInt() and 255).toString(16).padStart(2, '0') }

/** The feed can never supply a URL, installer action, path or executable command. */
internal data class UpdateInfo(val version: String, val identity: InstalledVersion, val bytes: Long, val sha: String) {
    val fileName get() = "Xiaoji-$version-" + identity.code + ".apk"
    // Only the semantic version belongs in offers, progress and installation prompts.
    val label get() = version
    val size get() = ((bytes + 1048575) / 1048576).toString() + " MB"

    companion object {
        const val MAX = 768L * 1024 * 1024
        private val versions = Regex("[0-9]{1,4}\\.[0-9]{1,4}\\.[0-9]{1,4}")
        private val digest = Regex("[a-f0-9]{64}")

        fun parse(data: JSONObject, current: InstalledVersion): UpdateInfo? {
            val remote = InstalledVersion(data.getString("package"), data.getLong("code"), data.getString("signer_sha256"))
            require(remote.product == current.product && remote.certificate == current.certificate && digest.matches(remote.certificate))
            require(remote.code in 1L..2100000000L && !data.optBoolean("debuggable", true))
            val version = data.getString("version")
            val length = data.getLong("apk_bytes")
            val hash = data.getString("sha256")
            require(versions.matches(version) && length in 1..MAX && digest.matches(hash))
            if (!current.accepts(remote)) return null
            return UpdateInfo(version, remote, length, hash)
        }

        fun copy(input: InputStream, target: File, expected: UpdateInfo?, progress: (Long) -> Unit): String {
            val limit = expected?.bytes ?: MAX
            val sum = MessageDigest.getInstance("SHA-256")
            var written = 0L
            var last = 0L
            target.outputStream().buffered().use { output ->
                val buffer = ByteArray(65536)
                while (true) {
                    val n = input.read(buffer)
                    if (n == -1) break
                    check(!Thread.currentThread().isInterrupted)
                    written += n
                    require(written <= limit)
                    sum.update(buffer, 0, n)
                    output.write(buffer, 0, n)
                    if (written - last >= 1024 * 1024) {
                        last = written
                        progress(written)
                    }
                }
            }
            require(written > 0 && (expected == null || written == expected.bytes))
            val sha = sum.digest().hex()
            require(expected == null || sha == expected.sha)
            return sha
        }

        @Suppress("DEPRECATION")
        fun inspect(pm: PackageManager, file: File, sha: String, expected: UpdateInfo?): UpdateInfo {
            val info = checkNotNull(pm.getPackageArchiveInfo(file.path, PackageManager.GET_SIGNING_CERTIFICATES))
            val flags = checkNotNull(info.applicationInfo).flags
            val version = checkNotNull(info.versionName)
            val identity = InstalledVersion.resolve(info)
            check(flags and (ApplicationInfo.FLAG_DEBUGGABLE or ApplicationInfo.FLAG_TEST_ONLY) == 0)
            check(versions.matches(version) && InstalledVersion.current(pm).accepts(identity))
            val actual = UpdateInfo(version, identity, file.length(), sha)
            require(expected == null || expected == actual)
            return actual
        }
    }
}
