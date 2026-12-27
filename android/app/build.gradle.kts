import java.util.Properties

plugins {
    // Kotlin is built into AGP 9: no kotlin-android plugin.
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.kotlin.serialization)
}

// The server's address stays out of the repo: it comes from local.properties, which git ignores,
// and only fills in the sign-in page.
val machine = Properties().apply {
    rootProject.file("local.properties").takeIf { it.exists() }?.inputStream()?.use(::load)
}

fun filled(name: String): String = (findProperty(name) ?: machine.getProperty(name) ?: "").toString()

android {
    namespace = "com.xern.xrnhub"
    // Compose 1.13 asks for 37.1 or later.
    compileSdk {
        version = release(37) { minorApiLevel = 2 }
    }

    defaultConfig {
        applicationId = "com.xern.xrnhub"
        minSdk = 26
        targetSdk = 37
        versionCode = 38
        versionName = "1.14.0"
        buildConfigField("String", "DEFAULT_ADDRESS", "\"${filled("hub.address")}\"")
        buildConfigField("String", "DEFAULT_USER", "\"${filled("hub.user")}\"")
    }

    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"))
            // The same key as the debug build, so this updates an installed copy and keeps its data.
            signingConfig = signingConfigs.getByName("debug")
        }
    }

    testOptions {
        unitTests.isIncludeAndroidResources = true
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

dependencies {
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(libs.androidx.activity.compose)
    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.compose.ui)
    implementation(libs.androidx.compose.material3)
    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.kotlinx.serialization.json)
    debugImplementation(libs.androidx.compose.ui.tooling)
    testImplementation(libs.junit)
    // Android itself off a phone: the apps' search providers and the intents that open a result.
    testImplementation(libs.robolectric)
    // And taps, typing and Back on its screens.
    testImplementation(platform(libs.androidx.compose.bom))
    testImplementation(libs.androidx.compose.ui.test.junit4)
}

// The ranking's cases are the server's own (data/Find.kt is a port of its find.py).
tasks.withType<Test>().configureEach {
    val cases = rootProject.file("../tests/search_cases.json")
    inputs.file(cases).withPathSensitivity(PathSensitivity.RELATIVE)
    systemProperty("xrnhub.searchCases", cases.absolutePath)
}
