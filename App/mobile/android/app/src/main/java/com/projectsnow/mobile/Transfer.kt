package com.projectsnow.mobile

import java.io.File
import java.io.OutputStream

/** One bounded file at a time. The only externally visible file is a PNG
 * explicitly shared by the user. Backups go through the document picker. */
internal class Transfer(private val folder: File) {
    data class Ready(val file: File, val name: String, val type: String)
    private var active: Ready? = null
    private var stream: OutputStream? = null
    private var length = 0
    private var expected = 0

    fun begin(name: String, type: String, size: Int) {
        require(size in 1..Policy.limit(type))
        val safe = Policy.filename(name, type)
        abort()
        folder.mkdirs()
        val file = File.createTempFile("output-", ".part", folder)
        active = Ready(file, safe, type)
        length = 0
        expected = size
        stream = file.outputStream().buffered()
    }

    fun write(chunk: ByteArray) {
        require(chunk.size in 1..Policy.MAX_CHUNK && length + chunk.size <= expected)
        checkNotNull(stream).write(chunk)
        length += chunk.size
    }

    fun finish(): Ready {
        check(expected == length)
        val export = checkNotNull(active)
        stream?.close()
        stream = null
        active = null
        return export
    }

    fun abort() {
        runCatching { stream?.close() }
        stream = null
        active?.file?.delete()
        active = null
    }
}
