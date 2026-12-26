plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.android)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.kotlin.serialization)
}

val localRouter = providers.gradleProperty("ambientLocalRouter").orNull == "true"
val accountApi = providers.gradleProperty("accountApiBaseUrl").orNull
val accountProject = providers.gradleProperty("accountSupabaseProject").orNull
val accountKey = providers.gradleProperty("accountSupabasePublishableKey").orNull
val callbackHost = providers.gradleProperty("accountCallbackHost").orNull
val reviewCallbackHost = providers.gradleProperty("reviewCallbackHost").orNull
val host = """(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}"""
val accounts = listOf(accountApi, accountProject, accountKey, callbackHost).any { it != null }
if (accounts) {
    require(accountApi?.matches(Regex("https://$host/")) == true) { "Set accountApiBaseUrl to an HTTPS origin ending in /" }
    require(callbackHost?.matches(Regex(host)) == true) { "Set accountCallbackHost to the verified App Link host" }
    require(accountProject?.matches(Regex("[a-z0-9]{20}")) == true) { "Invalid accountSupabaseProject" }
    require(accountKey?.matches(Regex("sb_publishable_[A-Za-z0-9_-]+")) == true) { "Invalid accountSupabasePublishableKey" }
    require(listOf("reviewApiBaseUrl", "reviewSupabaseProject", "reviewSupabasePublishableKey", "reviewCallbackHost").none {
        providers.gradleProperty(it).isPresent
    }) { "Do not mix account and emulator review endpoints" }
}

androidComponents.beforeVariants(androidComponents.selector().withBuildType("release")) { it.enable = accounts }

val phoneAssets = rootProject.file("../artifacts/phone-router/assets")
val prepareQuickOwner by tasks.registering(Exec::class) {
    workingDir(rootProject.file(".."))
    val python = if (System.getProperty("os.name").startsWith("Windows")) "python" else "python3"
    commandLine(python, "scripts/prepare_phone_router.py")
}
tasks.named("preBuild").configure { dependsOn(prepareQuickOwner) }

android {
    sourceSets.getByName("main").assets.srcDir(phoneAssets)
    androidResources.noCompress += "onnx"
    namespace = "com.timebox.android"
    compileSdk = 34

    defaultConfig {
        applicationId = "com.timebox.android"
        minSdk = 26
        targetSdk = 34
        versionCode = 1
        versionName = "0.1.0"

        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        buildConfigField("boolean", "RECORDING_PROTOTYPE", "false")
        buildConfigField("boolean", "MULTI_USER", "false")
        buildConfigField("boolean", "BATTLE_PLAN_SYNC", "false")
        buildConfigField("boolean", "BATTLE_PLAN_WRITES", "false")
        buildConfigField("String", "SUPABASE_PROJECT", "\"\"")
        buildConfigField("String", "SUPABASE_PUBLISHABLE_KEY", "\"\"")
        buildConfigField("String", "CALLBACK_HOST", "\"\"")
        manifestPlaceholders["callbackHost"] = "oauth"
        manifestPlaceholders["callbackScheme"] = "com.timebox.authproof"
        manifestPlaceholders["verifyCallback"] = "false"
    }

    // Public Firebase client identifiers are optional and scoped to account builds.
    if (accounts) {
        for (variant in listOf("debug", "release")) {
            buildTypes.getByName(variant) {
                val firebase = mapOf("google_app_id" to "firebaseAppId", "google_api_key" to "firebaseApiKey",
                    "gcm_defaultSenderId" to "firebaseSenderId", "project_id" to "firebaseProjectId")
                val configured = firebase.values.count { providers.gradleProperty(it).isPresent }
                require(configured == 0 || configured == firebase.size) { "Set all four public Firebase properties." }
                if (configured > 0) firebase.forEach { (name, property) ->
                    resValue("string", name, providers.gradleProperty(property).get())
                }
                buildConfigField("boolean", "MULTI_USER", "true")
                val sync = providers.gradleProperty("accountBattlePlanSync").getOrElse("true") == "true"
                buildConfigField("boolean", "BATTLE_PLAN_SYNC", sync.toString())
                buildConfigField("boolean", "BATTLE_PLAN_WRITES", (sync && providers.gradleProperty("battlePlanWrites").getOrElse("true") == "true").toString())
                buildConfigField("String", "DEFAULT_BASE_URL", "\"$accountApi\"")
                buildConfigField("String", "SUPABASE_PROJECT", "\"$accountProject\"")
                buildConfigField("String", "SUPABASE_PUBLISHABLE_KEY", "\"$accountKey\"")
                buildConfigField("String", "CALLBACK_HOST", "\"$callbackHost\"")
                manifestPlaceholders["callbackHost"] = callbackHost!!
                manifestPlaceholders["callbackScheme"] = "https"
                manifestPlaceholders["verifyCallback"] = "true"
                resValue("string", "review_app_name", if (variant == "debug" && providers.gradleProperty("reviewApplicationIdSuffix").isPresent) "Timebox Review" else "Timebox")
            }
            sourceSets.getByName(variant).manifest.srcFile("src/accountReview/AndroidManifest.xml")
        }
    }

    buildTypes {
        create("dev") {
            isDebuggable = true
            signingConfig = signingConfigs.getByName("debug")
            matchingFallbacks += "debug"
            applicationIdSuffix = ".issue353.dev"
            buildConfigField("boolean", "MULTI_USER", "true")
            val battlePlanSync = providers.gradleProperty("battlePlanSync").getOrElse("true") == "true"
            val battlePlanWrites = providers.gradleProperty("battlePlanWrites").getOrElse("true") == "true"
            buildConfigField("boolean", "BATTLE_PLAN_SYNC", battlePlanSync.toString())
            buildConfigField("boolean", "BATTLE_PLAN_WRITES", (battlePlanSync && battlePlanWrites).toString())
            val devPort = providers.gradleProperty("devApiPort").getOrElse("18054").toInt()
            require(devPort in 1024..65535)
            buildConfigField("String", "DEFAULT_BASE_URL", "\"http://10.0.2.2:$devPort/\"")
            resValue("string", "review_app_name", "Timebox Dev")
        }
        debug {
            buildConfigField("boolean", "RECORDING_PROTOTYPE", providers.gradleProperty("recordingPrototype").getOrElse("false"))
            // Optional isolated review install; ordinary debug builds keep their identity.
            applicationIdSuffix = providers.gradleProperty("reviewApplicationIdSuffix").orNull
            // 10.0.2.2 is the host machine from inside the emulator.
            // Port 8001 is the registered Timebox API allocation on this workspace.
            val apiUrl = providers.gradleProperty("reviewApiBaseUrl").getOrElse("http://10.0.2.2:8001/")
            val projectRef = providers.gradleProperty("reviewSupabaseProject").orNull
            val publishableKey = providers.gradleProperty("reviewSupabasePublishableKey").orNull
            if (projectRef != null || publishableKey != null || reviewCallbackHost != null) {
                require(applicationIdSuffix == ".issue353") { "Use -PreviewApplicationIdSuffix=.issue353 for account review" }
                require(projectRef != null && projectRef.matches(Regex("[a-z0-9]{20}"))) { "Invalid reviewSupabaseProject" }
                require(publishableKey != null && publishableKey.matches(Regex("sb_publishable_[A-Za-z0-9_-]+"))) { "Invalid reviewSupabasePublishableKey" }
                require(apiUrl == "http://10.0.2.2:18053/") { "Use the isolated planner review API" }
                if (reviewCallbackHost != null) {
                    require(reviewCallbackHost.matches(Regex(host))) { "Invalid reviewCallbackHost" }
                    buildConfigField("String", "CALLBACK_HOST", "\"$reviewCallbackHost\"")
                    manifestPlaceholders["callbackHost"] = reviewCallbackHost
                    manifestPlaceholders["callbackScheme"] = "https"
                    manifestPlaceholders["verifyCallback"] = "true"
                }
                buildConfigField("boolean", "MULTI_USER", "true")
                val sync = providers.gradleProperty("accountBattlePlanSync").getOrElse("true") == "true"
                buildConfigField("boolean", "BATTLE_PLAN_SYNC", sync.toString())
                buildConfigField("boolean", "BATTLE_PLAN_WRITES", (sync && providers.gradleProperty("battlePlanWrites").getOrElse("true") == "true").toString())
                buildConfigField("String", "SUPABASE_PROJECT", "\"$projectRef\"")
                buildConfigField("String", "SUPABASE_PUBLISHABLE_KEY", "\"$publishableKey\"")
                resValue("string", "review_app_name", "Timebox Review")
                sourceSets.getByName("debug").manifest.srcFile("src/accountReview/AndroidManifest.xml")
            }
            if (!accounts) buildConfigField("String", "DEFAULT_BASE_URL", "\"${apiUrl.replace("\\", "\\\\").replace("\"", "\\\"")}\"")
        }
        release {
            isMinifyEnabled = true
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro",
            )
        }
    }

    if (providers.gradleProperty("battlePlanBenchmark").orNull == "true") {
        testBuildType = "dev"
        sourceSets.getByName("androidTest").java.setSrcDirs(listOf("src/battlePlanBenchmark/java"))
    }
    for (variant in listOf("debug", "release", "dev")) {
        val enabled = variant == "debug" && localRouter && !accounts
        sourceSets.getByName(variant).java.srcDir(if (enabled) "src/localRouter/java" else "src/noRouter/java")
    }
    if (localRouter && !accounts) {
        sourceSets.getByName("androidTest").java.srcDir("src/localRouterTest/java")
    }
    sourceSets.getByName("androidTest").assets.srcDir("src/test/resources")
    sourceSets.getByName("debug").assets.srcDir("src/test/resources")
    sourceSets.getByName("dev").java.srcDir("src/release/java")
    sourceSets.getByName("debug").java.srcDir("src/google/java")
    sourceSets.getByName("release").java.srcDir("src/google/java")

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlinOptions {
        jvmTarget = "17"
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    packaging {
        resources {
            excludes += "/META-INF/{AL2.0,LGPL2.1}"
        }
    }

}

dependencies {
    implementation("com.google.firebase:firebase-messaging:24.1.2")
    implementation("com.nimbusds:nimbus-jose-jwt:10.11.1")
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.lifecycle.runtime.ktx)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(libs.androidx.activity.compose)

    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.ui)
    implementation(libs.androidx.ui.graphics)
    implementation(libs.androidx.ui.tooling.preview)
    implementation(libs.androidx.material3)
    implementation(libs.androidx.material.icons.extended)
    implementation(libs.androidx.navigation.compose)
    implementation(libs.androidx.work.runtime.ktx)

    implementation(libs.androidx.datastore.preferences)

    implementation(libs.retrofit)
    implementation(libs.retrofit.kotlinx.serialization)
    implementation(libs.okhttp)
    implementation(libs.okhttp.logging)
    implementation(libs.kotlinx.serialization.json)
    implementation("org.commonmark:commonmark:0.30.0")
    implementation("org.commonmark:commonmark-ext-gfm-tables:0.30.0")

    implementation("com.microsoft.onnxruntime:onnxruntime-android:1.23.2")
    debugImplementation(libs.androidx.ui.tooling)

    testImplementation(libs.junit)
    testImplementation("com.squareup.okhttp3:mockwebserver:4.12.0")
    testImplementation(libs.kotlinx.coroutines.test)
    androidTestImplementation(libs.androidx.junit)
    androidTestImplementation(libs.androidx.espresso.core)
    androidTestImplementation(platform(libs.androidx.compose.bom))
    androidTestImplementation("androidx.compose.ui:ui-test-junit4")
    debugImplementation("androidx.compose.ui:ui-test-manifest")
}
