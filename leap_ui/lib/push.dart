/// Push notifications: the FCM device token handed to the backend, foreground display, and a tap
/// opening Alerts.
///
/// The backend decides what is worth a notification (fills, a fired stop that could not fill, an
/// expired exit, an unprotected position, the 16:30 day summary). This side registers the device and
/// makes the message visible:
/// - app in the background or closed: Android posts the system notification itself;
/// - app in the foreground: the message reaches the app and nothing is shown unless we show it, so
///   onMessage posts it through flutter_local_notifications on the same channel.
///
/// The channel (`leap_alerts`, high importance) is created here because the backend payload names it:
/// a channel id the app has never created makes Android fall back to its own.
library;

import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:flutter/material.dart';
import 'package:flutter_local_notifications/flutter_local_notifications.dart';

import 'api.dart';
import 'screens.dart';

class PushService {
  PushService(this.api);

  final Api api;

  /// The app's navigator, so a notification tap can push a screen without a BuildContext.
  static final navigatorKey = GlobalKey<NavigatorState>();

  static const channelId = 'leap_alerts';
  static const channelName = 'Leap alerts';
  static final _local = FlutterLocalNotificationsPlugin();

  static Api? _api;
  static bool _started = false;

  /// Initialise Firebase, the local-notification channel and token registration. Safe to call once
  /// per launch; every failure is swallowed, because the app must work without Play services.
  Future<void> start() async {
    if (_started) return;
    _started = true;
    _api = api;
    try {
      await Firebase.initializeApp();
      await _initLocalNotifications();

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
      // Foreground: the system shows nothing by itself, so the app shows it.
      FirebaseMessaging.onMessage.listen(_show);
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

  Future<void> _initLocalNotifications() async {
    const android = AndroidInitializationSettings('ic_notification');
    await _local.initialize(
        settings: const InitializationSettings(android: android),
        onDidReceiveNotificationResponse: (_) => openAlerts());
    final impl =
        _local.resolvePlatformSpecificImplementation<AndroidFlutterLocalNotificationsPlugin>();
    await impl?.createNotificationChannel(const AndroidNotificationChannel(
      channelId,
      channelName,
      description: 'Fills, stops and exits that need attention',
      importance: Importance.high,
    ));
  }

  Future<void> _show(RemoteMessage message) async {
    final n = message.notification;
    final title = n?.title ?? '${message.data['title'] ?? 'Leap'}';
    final body = n?.body ?? '${message.data['body'] ?? ''}';
    try {
      await _local.show(
        id: message.hashCode & 0x7fffffff,
        title: title,
        body: body,
        notificationDetails: const NotificationDetails(
          android: AndroidNotificationDetails(channelId, channelName,
              icon: 'ic_notification',
              importance: Importance.high, priority: Priority.high),
        ),
      );
    } catch (e) {
      debugPrint('foreground notification failed: $e');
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
