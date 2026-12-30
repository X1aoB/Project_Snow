package android.webkit;

/** The framework's abstract error has only a package-private constructor.
 * This fixture is compiled exclusively into the Robolectric test classpath. */
public final class TestResourceError extends WebResourceError {
    @Override public int getErrorCode() { return WebViewClient.ERROR_CONNECT; }
    @Override public CharSequence getDescription() { return "connection failure"; }
}
