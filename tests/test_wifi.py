import unittest

from propertime_wifi.wifi import NetworkIdentity, matches_target


class WifiTests(unittest.TestCase):
    def test_matches_private_profile_id_when_ssid_is_hidden(self):
        network = NetworkIdentity(ssid=None, profile_id="profile-123")
        self.assertTrue(matches_target(network, "", "profile-123"))

    def test_rejects_other_network(self):
        network = NetworkIdentity(ssid="Other", profile_id="profile-other")
        self.assertFalse(matches_target(network, "Office", "profile-office"))


if __name__ == "__main__":
    unittest.main()
