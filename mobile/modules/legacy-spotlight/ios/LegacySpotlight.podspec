Pod::Spec.new do |s|
  s.name           = 'LegacySpotlight'
  s.version        = '1.0.0'
  s.summary        = 'Adds Legacy Dynasty to iPhone search under extra words'
  s.description    = 'Indexes one Core Spotlight item so home-screen search finds the app for words like dynasty or fantasy football.'
  s.author         = ''
  s.homepage       = 'https://docs.expo.dev/modules/'
  s.platforms      = { :ios => '16.4' }
  s.source         = { git: '' }
  s.static_framework = true

  s.dependency 'ExpoModulesCore'
  s.frameworks = 'CoreSpotlight', 'UniformTypeIdentifiers'

  s.pod_target_xcconfig = {
    'DEFINES_MODULE' => 'YES',
  }

  s.source_files = "**/*.{h,m,mm,swift,hpp,cpp}"
end
