-- expect: prelude-capability
module HimitsuBako.Core.PlantP (printable, f) where
printable :: Char -> Bool
printable c = c >= ' '
f = print (printable 'x')
