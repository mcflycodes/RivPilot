#pragma once
#include "rednose/helpers/ekf.h"
extern "C" {
void car_update_25(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_24(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_30(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_26(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_27(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_29(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_28(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_31(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_err_fun(double *nom_x, double *delta_x, double *out_8492593732775258742);
void car_inv_err_fun(double *nom_x, double *true_x, double *out_4867547733901989608);
void car_H_mod_fun(double *state, double *out_2292841945973718698);
void car_f_fun(double *state, double dt, double *out_8301054735439754407);
void car_F_fun(double *state, double dt, double *out_5754231435684402414);
void car_h_25(double *state, double *unused, double *out_3783481085520979232);
void car_H_25(double *state, double *unused, double *out_8770387454215864013);
void car_h_24(double *state, double *unused, double *out_5953213185535600007);
void car_H_24(double *state, double *unused, double *out_7041524335038549944);
void car_h_30(double *state, double *unused, double *out_1860583744963420625);
void car_H_30(double *state, double *unused, double *out_2759666278002070848);
void car_h_26(double *state, double *unused, double *out_8259625262377269771);
void car_H_26(double *state, double *unused, double *out_5028884135341807789);
void car_h_27(double *state, double *unused, double *out_7840810978590160438);
void car_H_27(double *state, double *unused, double *out_4934429589802495759);
void car_h_29(double *state, double *unused, double *out_6320839126506326726);
void car_H_29(double *state, double *unused, double *out_2249434933687678664);
void car_h_28(double *state, double *unused, double *out_5992717304114355098);
void car_H_28(double *state, double *unused, double *out_6716552739967974250);
void car_h_31(double *state, double *unused, double *out_2052059845575107614);
void car_H_31(double *state, double *unused, double *out_8801033416092824441);
void car_predict(double *in_x, double *in_P, double *in_Q, double dt);
void car_set_rotational_inertia(double x);
void car_set_center_to_front(double x);
void car_set_center_to_rear(double x);
void car_set_stiffness_front(double x);
void car_set_stiffness_rear(double x);
}