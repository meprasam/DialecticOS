library flet_dialectic_native;

import 'dart:async';
import 'package:flet/flet.dart';
import 'package:in_app_purchase/in_app_purchase.dart';
import 'package:speech_to_text/speech_to_text.dart';

class DialecticNativeServiceControl extends FletService {
  DialecticNativeServiceControl({required super.control});

  final InAppPurchase _iap = InAppPurchase.instance;
  final SpeechToText _stt = SpeechToText();

  @override
  void init() {
    super.init();
    control.addInvokeMethodListener(_invokeMethod);
  }

  @override
  void dispose() {
    control.removeInvokeMethodListener(_invokeMethod);
    super.dispose();
  }

  Future<dynamic> _invokeMethod(String name, dynamic args) async {
    final Map<String, dynamic> payload =
        (args is Map) ? Map<String, dynamic>.from(args) : <String, dynamic>{};
    switch (name) {
      case 'launch_billing_flow':
        return _launchBillingFlow(payload['product_id']?.toString() ?? '');
      case 'restore_purchases':
        return _restorePurchases();
      case 'listen_once':
        return _listenOnce(payload['locale_id']?.toString() ?? 'en_US');
      default:
        throw Exception('Unknown DialecticNativeService method: $name');
    }
  }

  Future<Map<String, dynamic>> _launchBillingFlow(String productId) async {
    final bool available = await _iap.isAvailable();
    if (!available) {
      return {'ok': false, 'reason': 'STORE_UNAVAILABLE'};
    }
    final ProductDetailsResponse response =
        await _iap.queryProductDetails({productId});
    if (response.productDetails.isEmpty) {
      return {'ok': false, 'reason': 'SKU_NOT_FOUND', 'product_id': productId};
    }
    final Completer<Map<String, dynamic>> completer = Completer();
    late final StreamSubscription<List<PurchaseDetails>> sub;
    sub = _iap.purchaseStream.listen((purchases) async {
      for (final p in purchases) {
        if (p.productID != productId) continue;
        if (p.status == PurchaseStatus.purchased ||
            p.status == PurchaseStatus.restored) {
          if (p.pendingCompletePurchase) {
            await _iap.completePurchase(p);
          }
          if (!completer.isCompleted) {
            completer.complete({
              'ok': true,
              'product_id': p.productID,
              'purchase_token': p.verificationData.serverVerificationData,
            });
          }
          await sub.cancel();
        } else if (p.status == PurchaseStatus.error ||
            p.status == PurchaseStatus.canceled) {
          if (!completer.isCompleted) {
            completer.complete({
              'ok': false,
              'reason': p.status.name.toUpperCase(),
            });
          }
          await sub.cancel();
        }
      }
    });
    final PurchaseParam param =
        PurchaseParam(productDetails: response.productDetails.first);
    await _iap.buyNonConsumable(purchaseParam: param);
    return completer.future.timeout(
      const Duration(seconds: 110),
      onTimeout: () {
        sub.cancel();
        return {'ok': false, 'reason': 'BILLING_TIMEOUT'};
      },
    );
  }

  Future<List<Map<String, dynamic>>> _restorePurchases() async {
    final bool available = await _iap.isAvailable();
    if (!available) return <Map<String, dynamic>>[];
    final List<Map<String, dynamic>> restored = <Map<String, dynamic>>[];
    final StreamSubscription<List<PurchaseDetails>> sub =
        _iap.purchaseStream.listen((purchases) async {
      for (final p in purchases) {
        if (p.status == PurchaseStatus.restored ||
            p.status == PurchaseStatus.purchased) {
          if (p.pendingCompletePurchase) {
            await _iap.completePurchase(p);
          }
          restored.add({
            'product_id': p.productID,
            'purchase_token': p.verificationData.serverVerificationData,
          });
        }
      }
    });
    await _iap.restorePurchases();
    await Future<void>.delayed(const Duration(seconds: 2));
    await sub.cancel();
    return restored;
  }

  Future<Map<String, dynamic>> _listenOnce(String localeId) async {
    final bool ready = await _stt.initialize();
    if (!ready) {
      return {'ok': false, 'reason': 'STT_UNAVAILABLE', 'transcript': ''};
    }
    final Completer<Map<String, dynamic>> completer = Completer();
    await _stt.listen(
      localeId: localeId,
      listenFor: const Duration(seconds: 15),
      pauseFor: const Duration(seconds: 3),
      onResult: (result) {
        if (result.finalResult && !completer.isCompleted) {
          completer.complete({
            'ok': true,
            'transcript': result.recognizedWords,
          });
        }
      },
    );
    return completer.future.timeout(
      const Duration(seconds: 16),
      onTimeout: () {
        _stt.stop();
        return {'ok': false, 'reason': 'STT_TIMEOUT', 'transcript': ''};
      },
    );
  }
}

class Extension extends FletExtension {
  @override
  FletService? createService(Control control) {
    if (control.type == 'DialecticNativeService') {
      return DialecticNativeServiceControl(control: control);
    }
    return null;
  }
}
