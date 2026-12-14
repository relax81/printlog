plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

// Signing key comes from the environment (GitHub secret). Without it the build uses the debug key.
val ksFile = System.getenv("PRINTLOG_KEYSTORE")?.let { file(it) }?.takeIf { it.exists() }

android {
    namespace = "app.printlog.share"
    compileSdk = 35

    defaultConfig {
        applicationId = "app.printlog.share"
        minSdk = 29
        targetSdk = 35
        versionCode = (System.getenv("PRINTLOG_VERSION_CODE") ?: "1").toInt()
        versionName = System.getenv("PRINTLOG_VERSION_NAME") ?: "1.0-dev"
    }

    signingConfigs {
        if (ksFile != null) {
            create("release") {
                storeFile = ksFile
                storePassword = System.getenv("PRINTLOG_KEYSTORE_PASSWORD")
                keyAlias = System.getenv("PRINTLOG_KEY_ALIAS") ?: "printlog"
                keyPassword = System.getenv("PRINTLOG_KEYSTORE_PASSWORD")
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"))
            signingConfig = if (ksFile != null) signingConfigs.getByName("release") else signingConfigs.getByName("debug")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
}
