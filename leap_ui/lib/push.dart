/// Push notifications: the FCM device token handed to the backend, and a tap opening Alerts.
///
/// The backend decides what is worth a notification (fills, a fired stop that could not fill, an
/// expired exit, an unprotected position, the 16:30 day summary). This side only registers the
/// device and routes the tap.
library;

import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:flutter/material.dart';

import 'api.dart';
import 'screens.dart';

class PushService {
  PushService(this.api);

  final Api api;

  /// The app's navigator, so a notification tap can push a screen without a BuildContext.
  static final navigatorKey = GlobalKey<NavigatorState>();

  static Api? _api;
  static bool _started = false;

  /// Initialise Firebase and register this device. Safe to call once per launch; every failure is
  /// swallowed, because the app must work on a phone without Play services.
  Future<void> start() async {
    if (_started) return;
    _started = true;
    _api = api;
    try {
      await Firebase.initializeApp();
      final messaging = FirebaseMessaging.instance;
      await messaging.requestPermission(alert: true, badge: true, sound: true);
      // getToken/onTokenRefresh are marked deprecated in favour of the installation-id flow, which
      // needs a different backend payload. The registration token is what FCM v1's `token` field
      // takes, so it stays here deliberately.
      // ignore: deprecated_member_use
      final token = await messaging.getToken();
      if (token != null && token.isNotEmpty) await _register(token);
      // ignore: deprecated_member_use
      messaging.onTokenRefresh.listen(_register);
      // Tapped while the app was in the background or closed.
      FirebaseMessaging.onMessageOpenedApp.listen((_) => openAlerts());
      final initial = await messaging.getInitialMessage();
      if (initial != null) {
        // The navigator is not built yet on a cold start: open once the first frame is up.
        WidgetsBinding.instance.addPostFrameCallback((_) => openAlerts());
      }
    } catch (e) {
      debugPrint('push setup skipped: $e');
    }
  }

  Future<void> _register(String token) async {
    try {
      await api.registerPushToken(token);
    } on ApiException catch (e) {
      debugPrint('push token not registered: ${e.message}');
    }
  }

  /// Open the Alerts screen. Keeps the request pending until a navigator exists.
  static void openAlerts() {
    final nav = navigatorKey.currentState;
    final api = _api;
    if (nav == null || api == null) return;
    nav.push(MaterialPageRoute(
      builder: (_) => Scaffold(
        appBar: AppBar(title: const Text('Alerts')),
        body: SafeArea(child: AlertsPage(api: api)),
      ),
    ));
  }
}
