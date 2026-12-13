#!/usr/bin/env python3
import base64, json, tempfile, unittest, os, zipfile, plistlib, subprocess
from unittest.mock import patch
from types import SimpleNamespace
from pathlib import Path
from xml.etree import ElementTree as ET
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat
from release_metadata import build,SPARKLE

class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.seed=bytes(range(32));self.key=Ed25519PrivateKey.from_private_bytes(self.seed);self.public=self.key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)
    def test_partial_release_has_only_passing_targets_and_valid_signatures(self):
        artifact=self.root/'ATIV-0.3.0-macos-arm64.zip'
        config=dict(application_id='com.tlolabs.ativ',repository='tlolabs/ativ',version='0.3.0',channel='stable',target='macos-arm64',public_key=base64.b64encode(self.public).decode())
        with zipfile.ZipFile(artifact,'w') as archive:
            archive.writestr('ATIV.app/Contents/Resources/update-config.json',json.dumps(config))
            archive.writestr('ATIV.app/Contents/Info.plist',plistlib.dumps(dict(CFBundleIdentifier='com.tlolabs.ativ',CFBundleVersion='0.3.0',CFBundleShortVersionString='0.3.0',SUPublicEDKey=config['public_key'])))
        payload=build(self.root,'0.3.0','stable','v0.3.0',self.seed,self.public)
        self.assertEqual(list(payload['assets']),['macos-arm64'])
        envelope=json.loads((self.root/'latest.json').read_text())
        self.key.public_key().verify(base64.b64decode(envelope['signature']),base64.b64decode(envelope['payload']))
        enclosure=ET.parse(self.root/'appcast-macos-arm64.xml').find('.//enclosure')
        self.key.public_key().verify(base64.b64decode(enclosure.attrib[f'{{{SPARKLE}}}edSignature']),artifact.read_bytes())
    def test_rejects_channel_tag_and_key_mismatch(self):
        for version,channel,tag in [('0.3.0-dev.1','stable','v0.3.0-dev.1'),('0.3.0','stable','v0.4.0'),('0.3.0','development','development')]:
            with self.assertRaises(ValueError):build(self.root,version,channel,tag,self.seed,self.public)
        with self.assertRaises(ValueError):build(self.root,'0.3.0','stable','v0.3.0',self.seed,bytes(32))
    def test_development_feed_is_retired(self):
        with self.assertRaises(ValueError):
            build(self.root,'0.3.0-dev.42','development','development',self.seed,self.public)
    def test_empty_release_fails(self):
        with self.assertRaises(ValueError):build(self.root,'0.3.0','stable','v0.3.0',self.seed,self.public)

    def test_release_key_and_sparkle_policy_survive_packaging(self):
        from configure_distribution import configure
        from validate_package import validate_identity
        contents = self.root / 'ATIV.app/Contents'
        contents.mkdir(parents=True)
        plist = contents / 'Info.plist'
        plist.write_bytes(plistlib.dumps({'CFBundleIdentifier': 'com.tlolabs.ativ'}))
        key = base64.b64encode(self.public).decode()
        other = base64.b64encode(bytes(32)).decode()
        with patch.dict(os.environ, {'ATIV_RELEASE': '1', 'ATIV_UPDATE_PUBLIC_KEY': key}, clear=True):
            configure(contents / 'MacOS', 'macos-arm64')
            config = json.loads((contents / 'Resources/update-config.json').read_bytes())
            info = plistlib.loads(plist.read_bytes())
            validate_identity(config, 'macos-arm64', info)
            with self.assertRaisesRegex(ValueError, 'release update key'):
                validate_identity(dict(config, public_key=other), 'macos-arm64', dict(info, SUPublicEDKey=other))
            for change in ({'SUPublicEDKey': other}, {'SUAllowsPackageUpdates': True}):
                with self.assertRaisesRegex(ValueError, 'Sparkle'):
                    validate_identity(config, 'macos-arm64', {**info, **change})
            with self.assertRaises(AssertionError):
                validate_identity(config, 'macos-arm64', dict(info, SUFeedURL='https://example.org/latest/download/appcast-macos-arm64.xml'))

    def test_development_package_is_distinct_from_authenticated_stable_release(self):
        from configure_distribution import ROOT, configure
        from validate_package import validate_identity
        import re
        base=re.search(r'^version = "([^"]+)"',(ROOT/'Cargo.toml').read_text(),re.M)[1]
        stage=self.root/'usr/lib/ativ'
        with patch.dict(os.environ,{'ATIV_CHANNEL':'development','ATIV_VERSION':base+'-dev.42'},clear=True):
            configure(stage,'linux-arm64-deb')
        config=json.loads((stage/'update-config.json').read_text())
        self.assertEqual((config['version'],config['channel']),(base+'-dev.42','development'))
        self.assertTrue((stage/'development-build').exists())
        with patch.dict(os.environ,{'ATIV_CHANNEL':'development','ATIV_VERSION':base+'-dev.42'},clear=True):
            validate_identity(config,'linux-arm64-deb')
        with patch.dict(os.environ,{'ATIV_CHANNEL':'stable','ATIV_VERSION':base},clear=True):
            with self.assertRaises(AssertionError):validate_identity(config,'linux-arm64-deb')
        macos=self.root/'ATIV.app/Contents/MacOS'
        macos.mkdir(parents=True)
        (macos.parent/'Info.plist').write_bytes(plistlib.dumps({'CFBundleIdentifier':'com.tlolabs.ativ'}))
        with patch.dict(os.environ,{'ATIV_CHANNEL':'development','ATIV_VERSION':base+'-dev.42'},clear=True):
            configure(macos,'macos-arm64')
            mac_config=json.loads((macos.parent/'Resources/update-config.json').read_text())
            validate_identity(mac_config,'macos-arm64',plistlib.loads((macos.parent/'Info.plist').read_bytes()))
        for channel,version in [('stable',base+'-dev.42'),('development',base),('development',base+'-dev.0'),('preview',base)]:
            with patch.dict(os.environ,{'ATIV_CHANNEL':channel,'ATIV_VERSION':version},clear=True):
                with self.assertRaises(ValueError):configure(stage,'linux-arm64-deb')
        with patch.dict(os.environ,{'ATIV_CHANNEL':'development','ATIV_VERSION':base+'-dev.42','ATIV_RELEASE':'1'},clear=True):
            with self.assertRaises(ValueError):configure(stage,'linux-arm64-deb')

class PublishTests(unittest.TestCase):
    def test_staged_windows_architecture_reads_pe_header_at_declared_offset(self):
        from validate_package import machine

        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / 'ATIV.exe'
            offset = 8192
            dos_header = bytearray(64)
            dos_header[:2] = b'MZ'
            dos_header[60:64] = offset.to_bytes(4, 'little')
            with binary.open('wb') as stream:
                stream.write(dos_header)
                stream.seek(offset)
                stream.write(b'PE\0\0' + (0xaa64).to_bytes(2, 'little'))

            machine(binary, 'windows-arm64')
            with self.assertRaisesRegex(AssertionError, 'wrong PE machine'):
                machine(binary, 'windows-x64')
            with binary.open('r+b') as stream:
                stream.truncate(offset + 4)
            with self.assertRaisesRegex(AssertionError, 'invalid PE header'):
                machine(binary, 'windows-arm64')

    def test_annotated_stable_tag_needs_no_cryptographic_signature(self):
        script=Path(__file__).with_name('verify_release_tag.sh').resolve()
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            (root/'Cargo.toml').write_text('[workspace.package]\nversion = "0.2.6"\n')
            subprocess.run(['git','init','-q'],cwd=root,check=True)
            subprocess.run(['git','-c','user.name=Test','-c','user.email=test@example.invalid',
                            '-c','commit.gpgsign=false','commit','--allow-empty','-qm','test'],cwd=root,check=True)
            subprocess.run(['git','-c','user.name=Test','-c','user.email=test@example.invalid',
                            '-c','tag.gpgsign=false','tag','-a','v0.2.6','-m','test'],cwd=root,check=True)
            env={key:value for key,value in os.environ.items() if not key.startswith('ATIV_RELEASE_SIGNING_')}
            env['GITHUB_REF_NAME']='v0.2.6'
            subprocess.run(['bash',str(script)],cwd=root,env=env,check=True)
            subprocess.run(['git','-c','user.name=Test','-c','user.email=test@example.invalid',
                            '-c','commit.gpgsign=false','commit','--allow-empty','-qm','later'],cwd=root,check=True)
            with self.assertRaises(subprocess.CalledProcessError):
                subprocess.run(['bash',str(script)],cwd=root,env=env,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

    def test_verified_publisher_rejects_wrong_architecture_and_missing_runtime(self):
        from publish_verified_artifacts import verify_package
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            good=root/'ATIV-0.3.0-windows-x64.zip'
            header=bytearray(128)
            header[:2]=b'MZ'
            header[60:64]=(64).to_bytes(4,'little')
            header[64:68]=b'PE\0\0'
            header[68:70]=(0x8664).to_bytes(2,'little')
            with zipfile.ZipFile(good,'w') as archive:
                for name in ('ATIV.exe','ativ-engine.exe','ffmpeg.exe','ffprobe.exe'):
                    archive.writestr(name,header)
            self.assertEqual(verify_package(good,'0.3.0'),'windows-x64')
            wrong=root/'ATIV-0.3.0-windows-arm64.zip'
            wrong.write_bytes(good.read_bytes())
            with self.assertRaisesRegex(ValueError,'wrong PE machine'):
                verify_package(wrong,'0.3.0')
            missing=root/'ATIV-0.3.0-macos-arm64.zip'
            with zipfile.ZipFile(missing,'w') as archive:
                archive.writestr('ATIV.app/Contents/MacOS/ATIV',b'not a package')
            with self.assertRaisesRegex(ValueError,'missing application or runtime'):
                verify_package(missing,'0.3.0')

    def test_collect_licenses_from_outside_repo(self):
        import sys
        script=Path(__file__).with_name('collect_licenses.py').resolve()
        with tempfile.TemporaryDirectory() as directory:
            for destination in (Path(directory)/'absolute licenses', Path('relative licenses')):
                with self.subTest(destination=destination):
                    subprocess.run([sys.executable,str(script),str(destination)],cwd=directory,check=True)
                    dest=Path(directory)/destination
                    index=json.loads((dest/'index.json').read_text())
                    core=next(item for item in index if item['name']=='avid-core')
                    self.assertTrue(core['files'])
                    self.assertTrue((dest.parent/'AVID_CORE_LICENSE.txt').is_file())
                    for name in core['files']:
                        self.assertTrue((dest/(core['name']+'-'+core['version'])/name).is_file())

class SigningSetupTests(unittest.TestCase):
    def test_only_a_single_developer_id_application_identity_is_accepted(self):
        from configure_macos_signing import developer_identity
        identity = 'Developer ID Application: Example (ABCDE12345)'
        self.assertEqual(developer_identity(f'1) ABC "{identity}"'), (identity, 'ABCDE12345'))
        for output in ['0 valid identities found', '"Apple Development: Example (ABCDE12345)"', f'"{identity}"\n"{identity}"']:
            with self.assertRaises(ValueError):
                developer_identity(output)

    def test_credential_failure_does_not_print_command_or_output(self):
        from configure_macos_signing import run
        failed = SimpleNamespace(returncode=1, stdout=b'', stderr=b'private-password')
        with patch('configure_macos_signing.subprocess.run', return_value=failed):
            with self.assertRaises(RuntimeError) as error:
                run(['notarytool', '--password', 'private-password'], purpose='Authentication')
        self.assertNotIn('private-password', str(error.exception))

if __name__=='__main__':unittest.main()
